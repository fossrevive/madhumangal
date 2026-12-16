"""Crash-safe persistent per-chat intake buffer and staging orchestrator."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import secrets
import shutil
import threading
from pathlib import Path
from typing import Any

from .b1_contract import B1_DELIVERY_CONTRACT_LINES
from .rules import TelegramRules, sanitize_filename
from .telegram_media import (
    BufferError,
    DownloadCallback,
    atomic_write_json,
    download_attachment_safely,
    extract_attachment_specs,
    extract_reply_context,
    format_ist_timestamp,
    unique_dest_path,
)

STATE_IDLE = "IDLE"
STATE_BUFFERING = "BUFFERING"
STATE_STAGED = "STAGED"
STATE_COMPILING = "COMPILING"
STATE_AWAITING_CONFIRM = "AWAITING_CONFIRM"
STATE_RUNNING = "RUNNING"
STATE_SUBMITTED = "SUBMITTED"

__all__ = [
    "BufferError",
    "BufferStore",
    "DownloadCallback",
    "STATE_AWAITING_CONFIRM",
    "STATE_BUFFERING",
    "STATE_COMPILING",
    "STATE_IDLE",
    "STATE_RUNNING",
    "STATE_STAGED",
    "STATE_SUBMITTED",
    "download_attachment_safely",
    "extract_attachment_specs",
    "extract_reply_context",
    "format_ist_timestamp",
]


class BufferStore:
    """Thread-safe persistent per-chat intake buffer and staging orchestrator."""

    def __init__(self, state_dir: Path, ist_offset_minutes: int = 330) -> None:
        self.state_dir = Path(state_dir)
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.ist_offset_minutes = ist_offset_minutes
        self._lock = threading.RLock()
        self._submit_locks: set[str] = set()

    def _chat_file(self, chat_id: str) -> Path:
        safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", str(chat_id).strip()) or "default"
        return self.state_dir / f"chat_{safe_id}.json"

    def _empty_record(self, chat_id: str) -> dict[str, Any]:
        return {
            "chat_id": str(chat_id),
            "state": STATE_IDLE,
            "session_id": "",
            "project_key": "",
            "project_dir": "",
            "effort": "medium",
            "created_at": "",
            "updated_at": "",
            "staged_dir": "",
            "manifest_path": "",
            "prompt_path": "",
            "ask_id": "",
            "job_id": "",
            "compiled_ask": None,
            "ceo_answers": [],
            "items": [],
            "attachments": [],
            "last_submitted": None,
        }

    def get_session(self, chat_id: str) -> dict[str, Any]:
        with self._lock:
            p = self._chat_file(chat_id)
            if not p.is_file():
                return self._empty_record(chat_id)
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                return data if isinstance(data, dict) else self._empty_record(chat_id)
            except (OSError, ValueError):
                return self._empty_record(chat_id)

    def _save(self, chat_id: str, record: dict[str, Any]) -> dict[str, Any]:
        record["updated_at"] = format_ist_timestamp(dt.datetime.now(dt.timezone.utc).timestamp(), self.ist_offset_minutes)
        atomic_write_json(self._chat_file(chat_id), record)
        return record

    def open_buffer(self, chat_id: str, project_key: str, project_dir: Path, effort: str) -> dict[str, Any]:
        with self._lock:
            cur = self.get_session(chat_id)
            if cur["state"] in (STATE_COMPILING, STATE_AWAITING_CONFIRM) or (
                cur["state"] in (STATE_BUFFERING, STATE_STAGED) and (cur.get("items") or cur.get("attachments"))
            ):
                raise BufferError(
                    f"Active {cur['state']} buffer ({cur['session_id']}) already holds "
                    f"{len(cur.get('items', []))} item(s). Send /agy confirm, /agy go, or /agy cancel first."
                )
            now_ist = dt.datetime.now(dt.timezone(dt.timedelta(minutes=self.ist_offset_minutes)))
            session_id = f"tg_{now_ist:%Y%m%d_%H%M%S}_{secrets.token_hex(3)}"
            rec = self._empty_record(chat_id)
            rec.update({
                "state": STATE_BUFFERING,
                "session_id": session_id,
                "project_key": project_key,
                "project_dir": str(project_dir.resolve()),
                "effort": effort,
                "created_at": now_ist.strftime("%Y-%m-%d %H:%M:%S IST"),
                "last_submitted": cur.get("last_submitted"),
            })
            return self._save(chat_id, rec)

    def append_item(
        self,
        chat_id: str,
        item: dict[str, Any],
        attachments: list[dict[str, Any]] | None = None,
        *,
        max_items: int = 50,
    ) -> dict[str, Any]:
        with self._lock:
            rec = self.get_session(chat_id)
            if rec["state"] != STATE_BUFFERING:
                raise BufferError(f"Cannot buffer message while state is {rec['state']}.")
            items = list(rec.get("items") or [])
            if len(items) >= max_items:
                raise BufferError(f"Buffer limit reached ({max_items} items). Send /agyset or /agygo.")
            items.append({**item, "seq": len(items) + 1})
            rec["items"] = items
            if attachments:
                rec["attachments"] = list(rec.get("attachments") or []) + attachments
            return self._save(chat_id, rec)

    def total_staged_bytes(self, chat_id: str) -> int:
        rec = self.get_session(chat_id)
        return sum(int(a.get("size_bytes") or 0) for a in (rec.get("attachments") or []))

    def stage_dir_for(self, rec: dict[str, Any]) -> Path:
        project_dir = Path(rec["project_dir"]).resolve()
        session_id = sanitize_filename(rec["session_id"])
        return project_dir / ".shared" / "tg_agy_stage" / session_id

    def stage_session(self, chat_id: str, rules: TelegramRules, *, guard_mode: str) -> dict[str, Any]:
        with self._lock:
            rec = self.get_session(chat_id)
            if rec["state"] == STATE_STAGED and rec.get("manifest_path") and Path(rec["manifest_path"]).is_file():
                return rec
            if rec["state"] != STATE_BUFFERING:
                raise BufferError("No active BUFFERING session. Send /agyready [project] [effort] first.")
            items = rec.get("items") or []
            atts = rec.get("attachments") or []
            if not items and not atts:
                raise BufferError("Intake buffer is empty. Send instructions or files before /agyset.")

            stage_dir = self.stage_dir_for(rec)
            (stage_dir / "attachments").mkdir(parents=True, exist_ok=True)
            prompt_path = stage_dir / "prompt.md"
            prompt_tmp = stage_dir / ".prompt.md.tmp"
            prompt_tmp.write_text(self._build_staged_prompt(rec, guard_mode=guard_mode), encoding="utf-8")
            os.replace(prompt_tmp, prompt_path)

            manifest = {
                "session_id": rec["session_id"],
                "chat_id": rec["chat_id"],
                "project_key": rec["project_key"],
                "project_dir": rec["project_dir"],
                "effort": rec["effort"],
                "guard_mode": guard_mode,
                "created_at": rec["created_at"],
                "staged_at": format_ist_timestamp(dt.datetime.now(dt.timezone.utc).timestamp(), rules.ist_offset_minutes),
                "items": items,
                "attachments": atts,
                "total_attachment_bytes": sum(int(a.get("size_bytes") or 0) for a in atts),
                "sha256_manifest": {a["stored_name"]: a["sha256"] for a in atts if "stored_name" in a and "sha256" in a},
            }
            manifest_path = stage_dir / "manifest.json"
            atomic_write_json(manifest_path, manifest)
            rec["state"] = STATE_STAGED
            rec["staged_dir"] = str(stage_dir)
            rec["manifest_path"] = str(manifest_path)
            rec["prompt_path"] = str(prompt_path)
            return self._save(chat_id, rec)

    def _build_staged_prompt(self, rec: dict[str, Any], *, guard_mode: str) -> str:
        lines = [
            f"# Telegram Relay Task Brief ({rec['session_id']})",
            "",
            f"- **Project:** `{rec['project_key']}` (`{rec['project_dir']}`)",
            f"- **Requested Effort:** `{rec['effort']}` | **Guard Mode:** `{guard_mode}`",
            f"- **Buffered Messages:** {len(rec.get('items') or [])} | **Attachments:** {len(rec.get('attachments') or [])}",
            "",
            "## Ordered Owner Instructions",
        ]
        for item in rec.get("items") or []:
            lines.append(f"### Message #{item['seq']} ({item.get('timestamp_ist') or 'unknown'}, msg_id={item.get('message_id')})")
            rc = item.get("reply_context")
            if isinstance(rc, dict):
                who = f"{rc.get('sender', 'unknown')} [{'bot' if rc.get('is_bot') else 'user'}]"
                lines.append(f"> **Replying to `{who}` (msg_id={rc.get('message_id')}, {rc.get('timestamp_ist', 'unknown')}):**")
                quoted = rc.get("quote_text") or rc.get("text") or f"[{rc.get('media_kind') or 'media'}]"
                lines.extend(f"> {qln}" for qln in (quoted.splitlines() or [""]))
                lines.append("")
            if str(item.get("text") or "").strip():
                lines.append(str(item["text"]).strip())
            if item.get("attachment_names"):
                lines.append("Attachments: " + ", ".join(f"`{n}`" for n in item["attachment_names"]))
            lines.append("")

        atts = rec.get("attachments") or []
        if atts:
            lines.append("## Staged Attachments")
            lines.extend(
                f"- `{a['stored_name']}` ({a['kind']}, {a['size_bytes']} bytes, sha256=`{a['sha256'][:16]}...`)"
                for a in atts
            )
            lines.append("")

        answers = rec.get("ceo_answers") or []
        if answers:
            lines.append("## CEO Clarifications")
            lines.extend(f"- #{idx}: {ans}" for idx, ans in enumerate(answers, 1))
            lines.append("")

        lines.extend([
            *B1_DELIVERY_CONTRACT_LINES,
            f"- Respect active `safe-fs-mcp` mode `{guard_mode}` (never delete files; archive only).",
        ])
        return "\n".join(lines).strip() + "\n"

    def set_compiling(self, chat_id: str, *, effort: str | None = None) -> dict[str, Any]:
        with self._lock:
            rec = self.get_session(chat_id)
            if rec["state"] not in (STATE_STAGED, STATE_AWAITING_CONFIRM, STATE_COMPILING):
                raise BufferError(f"Cannot compile from state {rec['state']}.")
            if effort:
                rec["effort"] = effort
            rec["state"] = STATE_COMPILING
            return self._save(chat_id, rec)

    def set_awaiting_confirm(self, chat_id: str, *, compiled_ask: dict[str, Any], rules: TelegramRules, guard_mode: str) -> dict[str, Any]:
        with self._lock:
            rec = self.get_session(chat_id)
            rec["state"] = STATE_AWAITING_CONFIRM
            rec["ask_id"] = str(compiled_ask.get("ask_id") or "")
            rec["job_id"] = str(compiled_ask.get("job_id") or rec["ask_id"])
            rec["compiled_ask"] = compiled_ask
            self._rewrite_staged_files(rec, guard_mode=guard_mode, compiled_ask=compiled_ask)
            return self._save(chat_id, rec)

    def append_ceo_answer(self, chat_id: str, answer_text: str) -> dict[str, Any]:
        with self._lock:
            rec = self.get_session(chat_id)
            if rec["state"] not in (STATE_AWAITING_CONFIRM, STATE_STAGED):
                raise BufferError("No ask is awaiting confirmation. Use /agy ready -> /agy go first.")
            cleaned = str(answer_text or "").strip()
            if not cleaned:
                raise BufferError("Usage: /agy answer <clarification text>")
            rec["ceo_answers"] = [*list(rec.get("ceo_answers") or []), cleaned]
            return self._save(chat_id, rec)

    def _rewrite_staged_files(self, rec: dict[str, Any], *, guard_mode: str, compiled_ask: dict[str, Any] | None) -> None:
        if rec.get("prompt_path"):
            p = Path(rec["prompt_path"])
            tmp = p.with_name(".prompt.md.tmp")
            tmp.write_text(self._build_staged_prompt(rec, guard_mode=guard_mode), encoding="utf-8")
            os.replace(tmp, p)
        if rec.get("manifest_path") and Path(rec["manifest_path"]).is_file():
            mp = Path(rec["manifest_path"])
            manifest = json.loads(mp.read_text(encoding="utf-8"))
            manifest.update({"effort": rec.get("effort"), "guard_mode": guard_mode, "ceo_answers": list(rec.get("ceo_answers") or [])})
            if compiled_ask is not None:
                manifest["compiled_ask"] = compiled_ask
            atomic_write_json(mp, manifest)

    def mark_running(self, chat_id: str) -> dict[str, Any]:
        with self._lock:
            rec = self.get_session(chat_id)
            rec["state"] = STATE_RUNNING
            return self._save(chat_id, rec)

    def get_mode(self, default_mode: str = "ceo") -> str:
        mode_file = self.state_dir / "relay_mode.json"
        if mode_file.is_file():
            try:
                val = str(json.loads(mode_file.read_text(encoding="utf-8")).get("mode") or "").strip().lower()
                if val in ("ceo", "direct"):
                    return val
            except (OSError, ValueError):
                pass
        return default_mode if default_mode in ("ceo", "direct") else "ceo"

    def set_mode(self, mode_raw: str) -> str:
        mode = (mode_raw or "").strip().lower()
        if mode not in ("ceo", "direct"):
            raise BufferError(f"Invalid /agy mode '{mode_raw}'. Use: ceo | direct")
        atomic_write_json(self.state_dir / "relay_mode.json", {"mode": mode})
        return mode

    def acquire_submit_lock(self, chat_id: str) -> bool:
        with self._lock:
            key = str(chat_id)
            if key in self._submit_locks:
                return False
            self._submit_locks.add(key)
            return True

    def release_submit_lock(self, chat_id: str) -> None:
        with self._lock:
            self._submit_locks.discard(str(chat_id))

    def mark_submitted(
        self,
        chat_id: str,
        *,
        task_id: str,
        executor_name: str,
        reply_to_message_id: int | None,
        job_id: str = "",
        final_state: str = STATE_SUBMITTED,
    ) -> dict[str, Any]:
        with self._lock:
            rec = self.get_session(chat_id)
            rec["state"] = final_state
            rec["last_submitted"] = {
                "session_id": rec.get("session_id"),
                "task_id": task_id,
                "job_id": job_id,
                "executor": executor_name,
                "stage_dir": rec.get("staged_dir"),
                "reply_to_message_id": reply_to_message_id,
                "submitted_at": format_ist_timestamp(dt.datetime.now(dt.timezone.utc).timestamp(), self.ist_offset_minutes),
            }
            return self._save(chat_id, rec)

    def cancel_session(self, chat_id: str) -> tuple[str, str]:
        with self._lock:
            rec = self.get_session(chat_id)
            prev_state, prev_id = rec["state"], rec.get("session_id") or ""
            archived_to = ""
            staged_dir = Path(rec["staged_dir"]) if rec.get("staged_dir") else None
            if staged_dir is None and rec.get("project_dir") and rec.get("session_id"):
                cand = self.stage_dir_for(rec)
                if cand.is_dir():
                    staged_dir = cand
            if staged_dir is not None and staged_dir.is_dir():
                cancelled_root = staged_dir.parent / "_cancelled"
                cancelled_root.mkdir(parents=True, exist_ok=True)
                dest = unique_dest_path(cancelled_root, staged_dir.name)
                shutil.move(str(staged_dir), str(dest))
                archived_to = str(dest)
            fresh = self._empty_record(chat_id)
            fresh["last_submitted"] = rec.get("last_submitted")
            self._save(chat_id, fresh)
            return prev_state, archived_to or prev_id
