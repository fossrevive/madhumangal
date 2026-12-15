"""Shared RAM probe, guard policy persistence, and card rendering helpers for RelayManager."""

from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
from typing import Any

from .executors import ExecutionRequest, ExecutionResult
from .formatter import esc, format_relay_card
from .rules import VALID_EFFORTS, TelegramRules

VALID_GUARD_MODES = ("ro", "safe_write", "code_repo")


def get_free_ram_gb() -> float | None:
    """Return current free physical RAM in GB using stdlib OS APIs (no subprocess)."""
    if os.name == "nt":
        try:
            class _MEMSTAT(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_uint32),
                    ("dwMemoryLoad", ctypes.c_uint32),
                    ("ullTotalPhys", ctypes.c_uint64),
                    ("ullAvailPhys", ctypes.c_uint64),
                    ("ullTotalPageFile", ctypes.c_uint64),
                    ("ullAvailPageFile", ctypes.c_uint64),
                    ("ullTotalVirtual", ctypes.c_uint64),
                    ("ullAvailVirtual", ctypes.c_uint64),
                    ("ullAvailExtendedVirtual", ctypes.c_uint64),
                ]

            stat = _MEMSTAT()
            stat.dwLength = ctypes.sizeof(_MEMSTAT)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return round(stat.ullAvailPhys / (1024 ** 3), 2)
        except Exception:
            return None
    try:
        meminfo = Path("/proc/meminfo")
        if meminfo.is_file():
            for line in meminfo.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("MemAvailable:"):
                    return round(int(line.split()[1]) / (1024 ** 2), 2)
    except Exception:
        return None
    return None


def is_effort_token(token: str) -> bool:
    """Return True if token names a supported AGY effort level or alias."""
    low = (token or "").strip().lower()
    return low in VALID_EFFORTS or low in ("extra-high", "extra_high", "extrahigh", "x-high")


def load_guard_policy(policy_path: Path, default_repo: Path) -> dict[str, Any]:
    """Load persistent guard policy JSON with safe_write defaults."""
    default_data: dict[str, Any] = {
        "mode": "safe_write",
        "profile": "desktop_personal",
        "allowed_roots": [str(default_repo)],
        "code_repo_roots": [str(default_repo)] if (default_repo / ".git").exists() else [],
    }
    if policy_path.is_file():
        try:
            loaded = json.loads(policy_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                default_data.update(loaded)
        except (OSError, ValueError):
            pass
    mode = str(default_data.get("mode") or "safe_write").strip().lower()
    if mode not in VALID_GUARD_MODES:
        mode = "safe_write"
    default_data["mode"] = mode
    return default_data


def save_guard_mode(policy_path: Path, default_repo: Path, mode_raw: str) -> dict[str, Any]:
    """Validate and atomically persist updated safe-fs-mcp guard mode."""
    mode = (mode_raw or "").strip().lower()
    if mode not in VALID_GUARD_MODES:
        raise ValueError(f"Invalid /guard mode '{mode_raw}'. Use: status | ro | safe_write | code_repo")
    policy = load_guard_policy(policy_path, default_repo)
    if mode == "code_repo" and not policy.get("code_repo_roots"):
        if (default_repo / ".git").exists():
            policy["code_repo_roots"] = [str(default_repo)]
        else:
            raise ValueError("Cannot switch to code_repo: no allowlisted Git repository root configured.")
    policy["mode"] = mode
    policy["profile"] = "git_repo" if mode == "code_repo" else ("read_only" if mode == "ro" else "desktop_personal")
    policy_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = policy_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(policy, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, policy_path)
    return policy


def format_status_card_html(
    rec: dict[str, Any],
    *,
    guard_mode: str,
    ram_gb: float | None,
    executor_name: str,
    default_effort: str,
    rules: TelegramRules,
) -> str:
    """Render /agystatus card."""
    ram_str = f"{ram_gb:.2f} GB free" if ram_gb is not None else "unknown"
    if ram_gb is not None and ram_gb < rules.min_free_ram_gb:
        ram_str += " (LOW RAM WARNING)"
    last_sub = rec.get("last_submitted")
    details = (
        f"Last Submitted: `{last_sub.get('task_id')}` via `{last_sub.get('executor')}`"
        if isinstance(last_sub, dict)
        else ""
    )
    return format_relay_card(
        "📊",
        "AGY Relay Status",
        fields=[
            ("State", rec["state"]),
            ("Session", rec.get("session_id") or "none"),
            ("Project", rec.get("project_key") or "-"),
            ("Effort", rec.get("effort") or default_effort),
            ("Guard", guard_mode),
            ("RAM", ram_str),
        ],
        summary=f"Items: {len(rec.get('items') or [])} | Attachments: {len(rec.get('attachments') or [])} | Executor: `{executor_name}`",
        details=details,
        rules=rules,
    )


def format_guard_card_html(pol: dict[str, Any], *, updated: bool, rules: TelegramRules) -> str:
    """Render /guard card."""
    heading = f"Guard Mode Updated -> {pol['mode']}" if updated else "Guard Policy Status"
    roots = "\n".join(f"- {r}" for r in (pol.get("allowed_roots") or []))
    code_roots = "\n".join(f"- {r}" for r in (pol.get("code_repo_roots") or []))
    return format_relay_card(
        "🛡️",
        heading,
        fields=[("Mode", pol["mode"]), ("Profile", str(pol.get("profile") or "-"))],
        summary="Delete/unlink tools are permanently absent across all modes.",
        details=f"Allowed Roots:\n{roots or '(none)'}\n\nCode Repo Roots:\n{code_roots or '(none)'}",
        rules=rules,
    )


def format_staged_card_html(staged: dict[str, Any], rules: TelegramRules) -> str:
    """Render /agyset staged summary card."""
    total_mb = round(sum(a.get("size_bytes", 0) for a in staged.get("attachments") or []) / (1024 * 1024), 2)
    return format_relay_card(
        "📦",
        "AGY Payload Staged",
        fields=[
            ("Session", staged["session_id"]),
            ("Project", staged["project_key"]),
            ("Effort", staged["effort"]),
            ("Items", str(len(staged.get("items") or []))),
            ("Files", f"{len(staged.get('attachments') or [])} ({total_mb} MB)"),
        ],
        summary=f"Manifest & prompt staged under <code>{esc(staged['staged_dir'])}</code>.",
        next_action="Send /agygo [effort] to submit or /agycancel to abort.",
        rules=rules,
    )


def format_execution_result_card(
    result: ExecutionResult,
    *,
    rules: TelegramRules,
    request: ExecutionRequest | None = None,
    free_ram_gb: float | None = None,
) -> str:
    """Format an ExecutionResult into one compact Telegram HTML card."""
    badge = "✅" if result.ok else "❌"
    if result.status == "QUEUED":
        badge = "🚀"
    elif result.status == "DRY_RUN":
        badge = "🧪"
    fields = [("Task", result.task_id), ("Status", result.status), ("Executor", result.executor_name)]
    if request is not None:
        fields.extend([("Project", request.project_key), ("Effort", request.effort), ("Guard", request.guard_mode)])
    if free_ram_gb is not None and free_ram_gb < rules.min_free_ram_gb:
        fields.append(("RAM Warn", f"{free_ram_gb:.2f} GB free (< {rules.min_free_ram_gb} GB)"))
    return format_relay_card(
        badge,
        f"AGY Relay {result.status}",
        fields=fields,
        summary=result.summary,
        details=result.details or result.error,
        next_action="Await final PASS/FAIL card once AGY completes." if result.status == "QUEUED" else "",
        rules=rules,
    )


def format_bridge_task_outcome_card(
    item: dict[str, Any],
    *,
    rules: TelegramRules,
    report_name: str = "",
    details: str = "",
) -> tuple[str, int | None]:
    """Format any completed bridge task (relay or drive outbox) for owner Telegram delivery."""
    code = int(item.get("code", 1))
    ok = code == 0
    relay_meta = item.get("telegram_relay") if isinstance(item.get("telegram_relay"), dict) else {}
    reply_to_id = relay_meta.get("reply_to_message_id")
    fields = [
        ("Task", str(item.get("task_id") or "?")),
        ("Project", str(item.get("project") or "madhumangal")),
        ("Effort", str(item.get("effort") or "-")),
        ("Duration", f"{item.get('mins', '?')}m"),
        ("Branch", str(item.get("branch") or "-")),
    ]
    if item.get("apk"):
        fields.append(("APK", str(item["apk"])))
    if report_name:
        fields.append(("Report", f"inbox/{report_name}"))
    summary = str(item.get("health") or ("PASS" if ok else f"FAIL (exit {code})"))
    if item.get("last_commit"):
        summary += f"\nCommit: `{item['last_commit']}`"
    card = format_relay_card(
        "✅" if ok else "❌",
        "Task Complete" if ok else "Task Failed",
        fields=fields,
        summary=summary,
        details=details,
        next_action="" if ok else "Inspect report in Drive inbox/ and send /resume if paused.",
        rules=rules,
    )
    return card, (int(reply_to_id) if isinstance(reply_to_id, int) else None)
