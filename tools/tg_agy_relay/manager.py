"""Manager-owned Telegram answering bot orchestration, guardrails, and outcome delivery."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .ask_compiler import (
    DEFAULT_RELAY_MODE,
    compile_ask_stage1,
    format_ceo_ask_card_html,
    matches_ask_identifier,
)
from .buffer_store import (
    STATE_AWAITING_CONFIRM, STATE_BUFFERING, STATE_COMPILING, STATE_IDLE,
    STATE_RUNNING, STATE_STAGED, STATE_SUBMITTED,
    BufferError, BufferStore, DownloadCallback,
)
from .telegram_media import prepare_buffered_item
from .executors import ExecutionRequest, ExecutionResult, OutboxAgyExecutor, RelayExecutor
from .formatter import esc, format_relay_card
from .help_renderer import get_default_relay_registry, parse_help_request, render_help
from .job_registry import DEFAULT_BRIDGE_INBOX, JobRegistry
from .relay_helpers import (
    format_bridge_task_outcome_card, format_execution_result_card, format_guard_card_html,
    format_job_card_html, format_jobs_list_html, format_mode_card_html,
    format_staged_card_html, format_status_card_html, get_free_ram_gb,
    is_effort_token, load_guard_policy, resolve_project_path, save_guard_mode, submit_staged_request,
)
from .rules import TelegramRules, load_rules, normalize_effort

LEGACY_RELAY_ALIASES = frozenset({"agyready", "agyset", "agygo", "agycancel", "agystatus"})
RELAY_COMMANDS = frozenset({"agy", "guard"}) | LEGACY_RELAY_ALIASES
_HELP_FLAGS = frozenset({"help", "-h", "--help"})


@dataclass(frozen=True)
class RelayResponse:
    """Structured Telegram relay response produced by RelayManager."""

    handled: bool
    ok: bool
    action: str
    html_text: str = ""
    reply_to_message_id: int | None = None
    data: dict[str, Any] = field(default_factory=dict)


class RelayManager:
    """Coordinates buffer intake, staging, guardrails, Job ID lookup, and compact HTML replies."""

    def __init__(
        self, *, default_repo: Path, projects_root: Path | None = None, allowed_chat_id: str | None = None,
        state_dir: Path | None = None, executor: RelayExecutor | None = None, outbox_dir: Path | None = None,
        rules: TelegramRules | None = None, host_rules_override: Path | None = None,
        guard_policy_path: Path | None = None, project_resolver: Callable[[str | None], tuple[str, Path]] | None = None,
        file_downloader: DownloadCallback | None = None, ram_checker: Callable[[], float | None] = get_free_ram_gb,
        default_effort: str = "medium", default_mode: str = DEFAULT_RELAY_MODE,
        job_registry: JobRegistry | None = None,
        inbox_dir: Path | None = DEFAULT_BRIDGE_INBOX, command_registry: list[dict[str, Any]] | None = None,
    ) -> None:
        self.default_repo = Path(default_repo).resolve()
        self.projects_root = Path(projects_root).resolve() if projects_root else self.default_repo.parent.resolve()
        self.allowed_chat_id = str(allowed_chat_id).strip() if allowed_chat_id else None
        self._rules_override, self._host_rules_override = rules, host_rules_override
        self.rules = rules or load_rules(self.default_repo, host_override_path=host_rules_override)
        self.store = BufferStore(state_dir or (self.default_repo / ".shared" / "tg_relay_state"), ist_offset_minutes=self.rules.ist_offset_minutes)
        self.guard_policy_path = Path(guard_policy_path or (self.default_repo / ".shared" / "safe_fs_guard_policy.json"))
        self.executor: RelayExecutor = executor or OutboxAgyExecutor(outbox_dir or (self.default_repo / ".shared" / "tg_relay_outbox"))
        self._project_resolver, self.file_downloader, self.ram_checker = project_resolver, file_downloader, ram_checker
        self.default_effort = normalize_effort(default_effort, default="medium")
        self.default_mode = default_mode if default_mode in ("ceo", "direct") else DEFAULT_RELAY_MODE
        self.job_registry = job_registry or JobRegistry(self.default_repo / ".shared" / "job_index.json", inbox_dir=inbox_dir)
        self.command_registry = command_registry

    def reload_rules(self) -> TelegramRules:
        if self._rules_override is None:
            self.rules = load_rules(self.default_repo, host_override_path=self._host_rules_override)
        return self.rules

    def _active_registry(self) -> list[dict[str, Any]]:
        return self.command_registry if self.command_registry is not None else get_default_relay_registry()

    def _resolve_project(self, raw_key: str | None) -> tuple[str, Path]:
        return resolve_project_path(
            raw_key, default_repo=self.default_repo, projects_root=self.projects_root,
            project_resolver=self._project_resolver, error_cls=BufferError,
        )

    def get_guard_policy(self) -> dict[str, Any]:
        return load_guard_policy(self.guard_policy_path, self.default_repo)

    def set_guard_mode(self, mode_raw: str) -> dict[str, Any]:
        try:
            return save_guard_mode(self.guard_policy_path, self.default_repo, mode_raw)
        except ValueError as exc:
            raise BufferError(str(exc)) from exc

    def handle_message(self, msg: dict[str, Any]) -> RelayResponse:
        """Process a full Telegram message dict (commands or buffered intake items)."""
        self.reload_rules()
        chat_id = str((msg.get("chat") or {}).get("id") or "").strip()
        msg_id = msg.get("message_id")
        if not chat_id:
            return RelayResponse(handled=False, ok=False, action="ignore_no_chat")
        if self.allowed_chat_id and chat_id != self.allowed_chat_id:
            return RelayResponse(handled=True, ok=False, action="unauthorized_chat")

        raw_text = str(msg.get("text") or "").strip()
        if raw_text.startswith("/"):
            parts = raw_text.split()
            cmd = parts[0].lower().split("@")[0].lstrip("/")
            if cmd in RELAY_COMMANDS:
                return self._dispatch_command(chat_id, cmd, parts[1:], msg_id, raw_text)
            if self.command_registry is None:
                is_help, _ = parse_help_request(raw_text, self._active_registry())
                if is_help:
                    return RelayResponse(True, True, "help", render_help(raw_text, self._active_registry(), rules=self.rules), msg_id)
            return RelayResponse(handled=False, ok=True, action="non_relay_command")

        session = self.store.get_session(chat_id)
        if session["state"] == STATE_BUFFERING:
            return self._ingest_buffered_message(chat_id, msg, session)
        if session["state"] == STATE_AWAITING_CONFIRM:
            msg_html = format_relay_card(
                "⏳", "Ask Awaiting Confirmation",
                summary=f"Ask <code>{esc(session.get('ask_id') or session['session_id'])}</code> is awaiting confirmation.",
                next_action="Send `/agy confirm`, `/agy answer <text>`, or `/agy cancel`.", rules=self.rules,
            )
            return RelayResponse(True, False, "awaiting_confirm_pending", msg_html, msg_id)
        if session["state"] == STATE_STAGED:
            msg_html = format_relay_card(
                "⚠️", "Buffer Already Staged",
                summary=f"Session <code>{esc(session['session_id'])}</code> is already staged.",
                next_action="Send `/agy go` to submit or `/agy cancel` to discard and start fresh.",
                rules=self.rules,
            )
            return RelayResponse(True, False, "already_staged", msg_html, msg_id)
        return RelayResponse(handled=False, ok=True, action="idle_passthrough")

    def _dispatch_command(self, chat_id: str, cmd: str, args: list[str], msg_id: int | None, raw_text: str) -> RelayResponse:
        if args and args[-1].lower() in _HELP_FLAGS:
            topic = f"{cmd} {' '.join(args[:-1])}".strip()
            return RelayResponse(True, True, "help", render_help(f"/help {topic}", self._active_registry(), rules=self.rules), msg_id)

        handlers = {
            "agy": lambda: self._cmd_agy(chat_id, args, msg_id),
            "agyready": lambda: self._cmd_ready(chat_id, args, msg_id),
            "agyset": lambda: self._cmd_set(chat_id, msg_id),
            "agygo": lambda: self._cmd_go(chat_id, args, msg_id),
            "agycancel": lambda: self._cmd_cancel(chat_id, msg_id),
            "agystatus": lambda: self._cmd_status(chat_id, msg_id),
            "guard": lambda: self._cmd_guard(args, msg_id),
        }
        try:
            return handlers[cmd]()
        except BufferError as exc:
            return RelayResponse(True, False, f"{cmd}_rejected", format_relay_card("❌", f"/{cmd} Rejected", summary=str(exc), rules=self.rules), msg_id)
        except Exception as exc:
            return RelayResponse(True, False, f"{cmd}_error", format_relay_card("❌", f"/{cmd} Failed", summary=str(exc), rules=self.rules), msg_id)

    def _cmd_agy(self, chat_id: str, args: list[str], msg_id: int | None) -> RelayResponse:
        if not args or args[0].lower() in _HELP_FLAGS:
            topic = f"agy {args[1]}" if len(args) > 1 else "agy"
            return RelayResponse(True, True, "help", render_help(f"/help {topic}", self._active_registry(), rules=self.rules), msg_id)
        sub = args[0].strip().lower()
        rest = args[1:]
        sub_handlers = {
            "ready": lambda: self._cmd_ready(chat_id, rest, msg_id),
            "set": lambda: self._cmd_set(chat_id, msg_id),
            "go": lambda: self._cmd_go(chat_id, rest, msg_id),
            "confirm": lambda: self._cmd_confirm(chat_id, rest, msg_id),
            "answer": lambda: self._cmd_answer(chat_id, rest, msg_id),
            "mode": lambda: self._cmd_mode(rest, msg_id),
            "status": lambda: self._cmd_status(chat_id, msg_id),
            "cancel": lambda: self._cmd_cancel(chat_id, msg_id),
            "job": lambda: self._cmd_job(rest, msg_id),
            "jobs": lambda: self._cmd_jobs(rest, msg_id),
        }
        if sub not in sub_handlers:
            raise BufferError(f"Unknown `/agy` subcommand '{sub}'. Send `/agy help` for usage.")
        return sub_handlers[sub]()

    def _cmd_ready(self, chat_id: str, args: list[str], msg_id: int | None) -> RelayResponse:
        proj_arg, effort_arg = None, None
        if len(args) == 1:
            if is_effort_token(args[0]):
                effort_arg = args[0]
            else:
                proj_arg = args[0]
        elif len(args) >= 2:
            proj_arg, effort_arg = args[0], args[1]

        try:
            effort = normalize_effort(effort_arg, default=self.default_effort)
        except ValueError as exc:
            raise BufferError(str(exc)) from exc

        project_key, project_dir = self._resolve_project(proj_arg)
        rec = self.store.open_buffer(chat_id, project_key, project_dir, effort)
        guard_mode = self.get_guard_policy()["mode"]
        card = format_relay_card(
            "🟢", "AGY Buffer Ready",
            fields=[("Session", rec["session_id"]), ("Project", project_key), ("Effort", effort), ("Guard", guard_mode)],
            summary="Send messages, replies, or files in order. Nothing executes until `/agy go`.",
            next_action="Send `/agy set` to stage or `/agy go` when ready.", rules=self.rules,
        )
        return RelayResponse(True, True, "ready", card, msg_id, rec)

    def _ingest_buffered_message(self, chat_id: str, msg: dict[str, Any], session: dict[str, Any]) -> RelayResponse:
        msg_id = msg.get("message_id")
        try:
            prepared = prepare_buffered_item(
                msg, stage_att_dir=self.store.stage_dir_for(session) / "attachments",
                used_bytes=self.store.total_staged_bytes(chat_id), rules=self.rules, file_downloader=self.file_downloader,
            )
            if prepared is None:
                return RelayResponse(handled=True, ok=True, action="buffered_noop", reply_to_message_id=msg_id)
            item, saved_atts, note_txt = prepared
            updated = self.store.append_item(chat_id, item, saved_atts, max_items=self.rules.max_buffered_items)
            return RelayResponse(
                True, True, "buffered",
                f"📥 <b>Buffered #{len(updated['items'])}</b>{esc(note_txt)} • <code>{esc(updated['session_id'])}</code>",
                msg_id, {"count": len(updated["items"]), "attachments": len(updated["attachments"])},
            )
        except BufferError as exc:
            return RelayResponse(True, False, "buffer_rejected", format_relay_card("❌", "Attachment / Buffer Rejected", summary=str(exc), rules=self.rules), msg_id)

    def _stage_internal(self, chat_id: str) -> dict[str, Any]:
        return self.store.stage_session(chat_id, self.rules, guard_mode=self.get_guard_policy()["mode"])

    def _cmd_set(self, chat_id: str, msg_id: int | None) -> RelayResponse:
        staged = self._stage_internal(chat_id)
        return RelayResponse(True, True, "staged", format_staged_card_html(staged, self.rules), msg_id, staged)

    def _compile_and_await(self, chat_id: str, *, effort: str | None = None, msg_id: int | None = None) -> RelayResponse:
        guard_mode = self.get_guard_policy()["mode"]
        compiling = self.store.set_compiling(chat_id, effort=effort)
        ask = compile_ask_stage1(compiling, guard_mode=guard_mode, effort=effort or compiling.get("effort"))
        saved = self.store.set_awaiting_confirm(chat_id, compiled_ask=ask.to_dict(), rules=self.rules, guard_mode=guard_mode)
        return RelayResponse(
            handled=True, ok=True, action="awaiting_confirm", reply_to_message_id=msg_id,
            data={"ask_id": ask.ask_id, "job_id": ask.job_id, "state": saved["state"], "repo_mismatch": ask.repo_mismatch, "open_doubts": list(ask.open_doubts)},
            html_text=format_ceo_ask_card_html(ask, rules=self.rules),
        )

    def _submit_staged(self, chat_id: str, staged: dict[str, Any], *, effort: str, msg_id: int | None) -> RelayResponse:
        _, result, job_id, html_card = submit_staged_request(
            store=self.store, executor=self.executor, job_registry=self.job_registry, rules=self.rules,
            chat_id=chat_id, staged=staged, effort=effort, guard_mode=self.get_guard_policy()["mode"],
            free_ram_gb=self.ram_checker(), msg_id=msg_id, running_state=STATE_RUNNING, submitted_state=STATE_SUBMITTED,
        )
        return RelayResponse(
            handled=True, ok=result.ok, action="submitted" if result.ok else "execute_failed", reply_to_message_id=msg_id,
            data={"job_id": job_id, "task_id": result.task_id, "status": result.status, "executor": result.executor_name, "state": self.store.get_session(chat_id)["state"]},
            html_text=html_card,
        )

    def _with_submit_lock(self, chat_id: str, fn: Callable[[], RelayResponse]) -> RelayResponse:
        if not self.store.acquire_submit_lock(chat_id):
            raise BufferError("Submission already in progress for this chat (double-submit blocked).")
        try:
            return fn()
        finally:
            self.store.release_submit_lock(chat_id)

    def _cmd_go(self, chat_id: str, args: list[str], msg_id: int | None) -> RelayResponse:
        def _run() -> RelayResponse:
            cur = self.store.get_session(chat_id)
            if cur["state"] in (STATE_SUBMITTED, STATE_RUNNING):
                raise BufferError(f"Session `{cur['session_id']}` was already submitted. Start a new one with `/agy ready`.")
            if cur["state"] == STATE_IDLE:
                raise BufferError("No active buffer. Send `/agy ready [project] [effort]` first.")
            fast_flag = any(a.strip().lower() == "--fast" for a in args)
            eff_tokens = [a for a in args if a.strip().lower() != "--fast"]
            try:
                effort_override = normalize_effort(eff_tokens[0], default=cur.get("effort") or self.default_effort) if eff_tokens else None
            except ValueError as exc:
                raise BufferError(str(exc)) from exc
            if cur["state"] == STATE_AWAITING_CONFIRM and not fast_flag:
                raise BufferError(f"Ask `{cur.get('ask_id') or cur['session_id']}` is awaiting confirmation. Send `/agy confirm`, `/agy answer <text>`, or `/agy go --fast`.")
            staged = cur if cur["state"] == STATE_AWAITING_CONFIRM else self._stage_internal(chat_id)
            effective_effort = effort_override or staged.get("effort") or self.default_effort
            if fast_flag or self.store.get_mode(self.default_mode) == "direct":
                return self._submit_staged(chat_id, staged, effort=effective_effort, msg_id=msg_id)
            return self._compile_and_await(chat_id, effort=effective_effort, msg_id=msg_id)
        return self._with_submit_lock(chat_id, _run)

    def _cmd_confirm(self, chat_id: str, args: list[str], msg_id: int | None) -> RelayResponse:
        def _run() -> RelayResponse:
            cur = self.store.get_session(chat_id)
            if cur["state"] != STATE_AWAITING_CONFIRM:
                raise BufferError("No ask awaiting confirmation. Use `/agy ready` -> `/agy go` first.")
            if args and not matches_ask_identifier(args[0], cur):
                raise BufferError(f"Ask `{args[0]}` does not match active awaiting ask `{cur.get('ask_id') or cur['session_id']}`.")
            return self._submit_staged(chat_id, cur, effort=cur.get("effort") or self.default_effort, msg_id=msg_id)
        return self._with_submit_lock(chat_id, _run)

    def _cmd_answer(self, chat_id: str, args: list[str], msg_id: int | None) -> RelayResponse:
        self.store.append_ceo_answer(chat_id, " ".join(args))
        return self._compile_and_await(chat_id, msg_id=msg_id)

    def _cmd_mode(self, args: list[str], msg_id: int | None) -> RelayResponse:
        if not args or args[0].strip().lower() in ("status", "show", "get"):
            mode = self.store.get_mode(self.default_mode)
            return RelayResponse(True, True, "mode", format_mode_card_html(mode, updated=False, rules=self.rules), msg_id, {"mode": mode})
        mode = self.store.set_mode(args[0])
        return RelayResponse(True, True, "mode", format_mode_card_html(mode, updated=True, rules=self.rules), msg_id, {"mode": mode})

    def _cmd_cancel(self, chat_id: str, msg_id: int | None) -> RelayResponse:
        prev_state, info = self.store.cancel_session(chat_id)
        card = format_relay_card(
            "🛑", "AGY Buffer Cancelled", fields=[("Previous State", prev_state), ("Archived", info or "none")],
            summary="Buffer reset to IDLE (staged files archived safely, never deleted).", rules=self.rules,
        )
        return RelayResponse(True, True, "cancelled", card, msg_id)

    def _cmd_status(self, chat_id: str, msg_id: int | None) -> RelayResponse:
        rec = self.store.get_session(chat_id)
        guard_mode = self.get_guard_policy()["mode"]
        ram_gb = self.ram_checker()
        card = format_status_card_html(
            rec, guard_mode=guard_mode, ram_gb=ram_gb, executor_name=self.executor.name,
            default_effort=self.default_effort, rules=self.rules, recent_jobs=self.job_registry.list_jobs(5),
            relay_mode=self.store.get_mode(self.default_mode),
        )
        return RelayResponse(True, True, "status", card, msg_id, {"state": rec["state"], "guard_mode": guard_mode, "free_ram_gb": ram_gb})

    def _cmd_job(self, args: list[str], msg_id: int | None) -> RelayResponse:
        if not args:
            raise BufferError("Usage: `/agy job <J-xxxxxx | task_id>`")
        rec = self.job_registry.lookup_job(args[0])
        if rec is None:
            card = format_relay_card(
                "❓", "Job Not Found",
                summary=f"No job matched `{args[0]}` in `.shared/job_index.json` or Drive inbox reports.",
                next_action="Send `/agy jobs` to list recent Job IDs.", rules=self.rules,
            )
            return RelayResponse(True, False, "job_not_found", card, msg_id)
        return RelayResponse(True, True, "job_info", format_job_card_html(rec, self.rules), msg_id, rec)

    def _cmd_jobs(self, args: list[str], msg_id: int | None) -> RelayResponse:
        limit = 8
        if args:
            if not args[0].isdigit():
                raise BufferError("Usage: `/agy jobs [1..20]`")
            limit = max(1, min(20, int(args[0])))
        jobs = self.job_registry.list_jobs(limit=limit)
        return RelayResponse(True, True, "jobs_list", format_jobs_list_html(jobs, self.rules, limit=limit), msg_id, {"jobs": jobs})

    def _cmd_guard(self, args: list[str], msg_id: int | None) -> RelayResponse:
        sub = args[0].strip().lower() if args else "status"
        is_query = sub in ("status", "show", "get")
        pol = self.get_guard_policy() if is_query else self.set_guard_mode(sub)
        return RelayResponse(True, True, "guard", format_guard_card_html(pol, updated=not is_query, rules=self.rules), msg_id, pol)

    def format_execution_result(
        self, result: ExecutionResult, *, request: ExecutionRequest | None = None,
        free_ram_gb: float | None = None, job_id: str | None = None,
    ) -> str:
        """Format executor outcome into one compact Telegram HTML card."""
        return format_execution_result_card(result, rules=self.rules, request=request, free_ram_gb=free_ram_gb, job_id=job_id)

    def format_bridge_task_outcome(
        self, item: dict[str, Any], report_name: str = "", *, details: str = "", usage_footer: str = "",
    ) -> tuple[str, int | None]:
        """Format any completed bridge task (relay or drive outbox) for Telegram owner delivery."""
        self.reload_rules()
        return format_bridge_task_outcome_card(
            item, rules=self.rules, report_name=report_name, details=details, usage_footer=usage_footer,
        )
