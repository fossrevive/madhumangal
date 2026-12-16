"""Shared RAM probe, guard policy persistence, and card rendering helpers for RelayManager."""

from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
from typing import Any

from .b1_contract import build_three_part_sections
from .executors import ExecutionRequest, ExecutionResult, RelayExecutor
from .formatter import esc, format_app_changelog_html, format_relay_card
from .job_registry import JobRegistry, format_elapsed, make_job_id, normalize_job_status, status_icon
from .rules import VALID_EFFORTS, TelegramRules, load_rules

VALID_GUARD_MODES = ("ro", "safe_write", "code_repo")


def get_free_ram_gb() -> float | None:
    """Return current free physical RAM in GB using stdlib OS APIs (no subprocess)."""
    if os.name == "nt":
        try:
            class _MEMSTAT(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_uint32), ("dwMemoryLoad", ctypes.c_uint32),
                    ("ullTotalPhys", ctypes.c_uint64), ("ullAvailPhys", ctypes.c_uint64),
                    ("ullTotalPageFile", ctypes.c_uint64), ("ullAvailPageFile", ctypes.c_uint64),
                    ("ullTotalVirtual", ctypes.c_uint64), ("ullAvailVirtual", ctypes.c_uint64),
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
    default_data["mode"] = mode if mode in VALID_GUARD_MODES else "safe_write"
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
    rec: dict[str, Any], *, guard_mode: str, ram_gb: float | None,
    executor_name: str, default_effort: str, rules: TelegramRules,
    recent_jobs: list[dict[str, Any]] | None = None, relay_mode: str = "ceo",
) -> str:
    """Render /agy status card."""
    ram_str = f"{ram_gb:.2f} GB free" if ram_gb is not None else "unknown"
    if ram_gb is not None and ram_gb < rules.min_free_ram_gb:
        ram_str += " (LOW RAM WARNING)"
    last_sub = rec.get("last_submitted")
    details = (
        f"Last Submitted: `{last_sub.get('job_id') or make_job_id(str(last_sub.get('task_id') or ''))}` "
        f"(`{last_sub.get('task_id')}`) via `{last_sub.get('executor')}`"
        if isinstance(last_sub, dict)
        else ""
    )
    if recent_jobs:
        active = [j for j in recent_jobs if j.get("status") in ("RUNNING", "QUEUED")][:3]
        if active:
            act_txt = "\n".join(f"- `{j['job_id']}` {j['project']} [{j['status']}]" for j in active)
            details = f"{details}\n\nActive Jobs:\n{act_txt}".strip()
    return format_relay_card(
        "📊",
        "AGY Relay Status",
        fields=[
            ("State", rec["state"]),
            ("Session", rec.get("session_id") or "none"),
            ("Project", rec.get("project_key") or "-"),
            ("Effort", rec.get("effort") or default_effort),
            ("Mode", relay_mode),
            ("Guard", guard_mode),
            ("RAM", ram_str),
        ],
        summary=f"Items: {len(rec.get('items') or [])} | Attachments: {len(rec.get('attachments') or [])} | Executor: `{executor_name}`",
        details=details,
        rules=rules,
    )


def format_mode_card_html(mode: str, *, updated: bool, rules: TelegramRules) -> str:
    """Render /agy mode card."""
    heading = f"Relay Mode -> {mode.upper()}" if updated else f"Active Relay Mode: {mode.upper()}"
    desc = (
        "CEO 2-stage ask compiler enabled (`IDLE -> BUFFERING -> STAGED -> COMPILING -> AWAITING_CONFIRM -> RUNNING`). "
        "Use `/agy go --fast` for trivial tasks."
        if mode == "ceo"
        else "Direct mode enabled (`/agy go` skips confirmation gate)."
    )
    return format_relay_card(
        "🧭", heading, fields=[("Mode", mode)], summary=desc,
        next_action="Send `/agy mode ceo` or `/agy mode direct` to switch.", rules=rules,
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
    """Render /agy set staged summary card."""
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
        next_action="Send /agy go [effort] to submit or /agy cancel to abort.",
        rules=rules,
    )


def format_execution_result_card(
    result: ExecutionResult, *, rules: TelegramRules,
    request: ExecutionRequest | None = None, free_ram_gb: float | None = None,
    job_id: str | None = None,
) -> str:
    """Format an ExecutionResult into one compact Telegram HTML card with Job ID and 3-part summary."""
    badge = "🚀" if result.status == "QUEUED" else ("🧪" if result.status == "DRY_RUN" else ("✅" if result.ok else "❌"))
    jid = job_id or make_job_id(result.task_id)
    fields = [("Job", jid), ("Task", result.task_id), ("Status", result.status), ("Executor", result.executor_name)]
    if request is not None:
        fields.extend([("Project", request.project_key), ("Effort", request.effort), ("Guard", request.guard_mode)])
    if free_ram_gb is not None and free_ram_gb < rules.min_free_ram_gb:
        fields.append(("RAM Warn", f"{free_ram_gb:.2f} GB free (< {rules.min_free_ram_gb} GB)"))
    three_part = build_three_part_sections(ok=result.ok, health=result.summary, queued=(result.status == "QUEUED"))
    summary_txt = f"{result.summary}\n\n{three_part}" if result.summary else three_part
    return format_relay_card(
        badge,
        f"AGY Relay {result.status}",
        fields=fields,
        summary=summary_txt,
        details=result.details or result.error,
        next_action="Await final PASS/FAIL card once AGY completes." if result.status == "QUEUED" else "",
        rules=rules,
    )


def format_bridge_task_outcome_card(
    item: dict[str, Any], *, rules: TelegramRules, report_name: str = "",
    details: str = "", usage_footer: str = "",
) -> tuple[str, int | None]:
    """Format any completed bridge task into a 3-part outcome card with Job ID & usage footer."""
    code = int(item.get("code", 1))
    ok = code == 0
    relay_meta = item.get("telegram_relay") if isinstance(item.get("telegram_relay"), dict) else {}
    reply_to_id = relay_meta.get("reply_to_message_id")
    task_id = str(item.get("task_id") or "?")
    job_id = str(item.get("job_id") or make_job_id(task_id))
    branch = str(item.get("branch") or "-")
    commit = str(item.get("last_commit") or "")
    fields = [
        ("Job", job_id), ("Task", task_id), ("Project", str(item.get("project") or "madhumangal")),
        ("Effort", str(item.get("effort") or "-")), ("Duration", f"{item.get('mins', '?')}m"), ("Branch", branch),
    ]
    if item.get("apk"):
        fields.append(("APK", str(item["apk"])))
    if report_name:
        fields.append(("Report", f"inbox/{report_name}"))
    health = str(item.get("health") or ("PASS" if ok else f"FAIL (exit {code})"))
    three_part = build_three_part_sections(
        ok=ok, branch=branch, commit=commit, health=health,
        done_items=item.get("done_items"), expect_items=item.get("expect_items"),
        not_expect_items=item.get("not_expect_items"),
    )
    summary = f"Commit: `{commit}`\n\n{three_part}" if commit else three_part
    changelog_html = format_app_changelog_html(item.get("app_changes"))
    if changelog_html:
        summary = f"{summary}\n\n{changelog_html}"
    footer = str(usage_footer or item.get("usage_footer") or "").strip()
    if footer:
        summary = f"{summary}\n\n{footer}"
    card = format_relay_card(
        "✅" if ok else "❌", "Task Complete" if ok else "Task Failed",
        fields=fields, summary=summary, details=details,
        next_action="" if ok else "Inspect report in Drive inbox/ and send /resume if paused.",
        rules=rules,
    )
    return card, (int(reply_to_id) if isinstance(reply_to_id, int) else None)


def format_job_card_html(job: dict[str, Any], rules: TelegramRules | None = None) -> str:
    """Format one Job ID lookup record as a compact Telegram HTML card."""
    cfg = rules or load_rules(host_override_path=None)
    st = normalize_job_status(str(job.get("status") or ""), exit_code=job.get("exit_code"))
    fields = [
        ("Job", str(job.get("job_id") or "-")),
        ("Task", str(job.get("task_id") or "-")),
        ("Status", f"{st}" + (f" (exit {job['exit_code']})" if job.get("exit_code") is not None else "")),
        ("Project", str(job.get("project") or "-")),
        ("Effort", str(job.get("effort") or "-")),
        ("Duration", format_elapsed(job.get("elapsed_sec"))),
    ]
    if job.get("branch"):
        fields.append(("Branch", str(job["branch"])))
    if job.get("commit"):
        fields.append(("Commit", str(job["commit"])[:48]))
    if job.get("report_path"):
        fields.append(("Report", str(job["report_path"])))
    parts: list[str] = [str(job["summary"])] if job.get("summary") else []
    if job.get("done_items"):
        parts.append("**✅ Done:** " + "; ".join(str(x) for x in job["done_items"]))
    if job.get("expect_items"):
        parts.append("**🎯 Expect:** " + "; ".join(str(x) for x in job["expect_items"]))
    if job.get("not_expect_items"):
        parts.append("**🚫 Do NOT Expect:** " + "; ".join(str(x) for x in job["not_expect_items"]))
    return format_relay_card(
        status_icon(st), f"Job {job.get('job_id') or '?'}",
        fields=fields, summary="\n\n".join(parts) if parts else "No summary recorded.", rules=cfg,
    )


def format_jobs_list_html(jobs: list[dict[str, Any]], rules: TelegramRules | None = None, *, limit: int = 8) -> str:
    """Render recent jobs list for /agy jobs [n]."""
    cfg = rules or load_rules(host_override_path=None)
    if not jobs:
        return format_relay_card(
            "📋", "Recent AGY Jobs",
            summary="No jobs recorded yet in `.shared/job_index.json`.",
            next_action="Use `/agy job <id>` to search historical reports or `/agy ready` to start.",
            rules=cfg,
        )
    lines = []
    for rec in jobs[: max(1, min(20, limit))]:
        st = normalize_job_status(str(rec.get("status") or ""), exit_code=rec.get("exit_code"))
        lines.append(
            f"{status_icon(st)} <code>{esc(rec.get('job_id') or '?')}</code> • "
            f"<b>{esc(rec.get('project') or '-')}</b> ({esc(rec.get('effort') or '-')}, "
            f"{esc(format_elapsed(rec.get('elapsed_sec')))}) [{esc(st)}]"
        )
    return format_relay_card(
        "📋", f"Recent AGY Jobs ({len(jobs)})", summary="\n".join(lines),
        next_action="Send `/agy job <J-xxxxxx>` for full summary & 3-part outcome.", rules=cfg,
    )


def submit_staged_request(
    *,
    store: Any,
    executor: RelayExecutor,
    job_registry: JobRegistry,
    rules: TelegramRules,
    chat_id: str,
    staged: dict[str, Any],
    effort: str,
    guard_mode: str,
    free_ram_gb: float | None,
    msg_id: int | None,
    running_state: str,
    submitted_state: str,
) -> tuple[ExecutionRequest, ExecutionResult, str, str]:
    """Execute staged request, update JobRegistry & BufferStore, and return (req, res, job_id, html)."""
    store.mark_running(chat_id)
    prompt_path = Path(staged["prompt_path"])
    request = ExecutionRequest(
        task_id=str(staged["session_id"]), session_id=staged["session_id"], chat_id=chat_id,
        project_key=staged["project_key"], project_dir=Path(staged["project_dir"]),
        stage_dir=Path(staged["staged_dir"]), manifest_path=Path(staged["manifest_path"]),
        prompt_path=prompt_path, prompt_text=prompt_path.read_text(encoding="utf-8"),
        effort=effort, guard_mode=guard_mode, reply_to_message_id=msg_id,
        telegram_rules=rules.to_dict(), attachments=list(staged.get("attachments") or []),
        compiled_ask=staged.get("compiled_ask"),
    )
    result = executor.execute(request)
    if result.status == "QUEUED":
        job_rec = job_registry.record_queued(result.task_id, project=request.project_key, effort=effort, summary=result.summary)
    else:
        job_rec = job_registry.record_completion(
            result.task_id, status=result.status, exit_code=result.exit_code,
            project=request.project_key, effort=effort, summary=result.summary, report_path=result.report_path,
        )
    job_id = job_rec["job_id"]
    if result.ok:
        final_state = running_state if result.status == "QUEUED" else submitted_state
        store.mark_submitted(chat_id, task_id=result.task_id, executor_name=result.executor_name, reply_to_message_id=msg_id, job_id=job_id, final_state=final_state)
    html_card = format_execution_result_card(result, rules=rules, request=request, free_ram_gb=free_ram_gb, job_id=job_id)
    return request, result, job_id, html_card


def resolve_project_path(
    raw_key: str | None,
    *,
    default_repo: Path,
    projects_root: Path,
    project_resolver: Any = None,
    error_cls: type[Exception] = ValueError,
) -> tuple[str, Path]:
    """Validate and sandbox-check a target project key into (project_key, resolved_dir)."""
    key = (raw_key or "madhumangal").strip() or "madhumangal"
    if ".." in key or key.startswith(("/", "\\")) or ":" in key:
        raise error_cls(f"Invalid project identifier '{key}'.")
    if project_resolver is not None:
        resolved_key, resolved_dir = project_resolver(key)
    elif key.lower() == "madhumangal":
        resolved_key, resolved_dir = "madhumangal", default_repo
    else:
        norm = key.replace("\\", "/").strip("/")
        candidate = (projects_root / norm).resolve()
        if not candidate.is_dir():
            raise error_cls(f"Unknown project '{key}' inside {projects_root}.")
        resolved_key, resolved_dir = norm, candidate
    resolved_path = Path(resolved_dir).resolve()
    if not any(resolved_path == b or b in resolved_path.parents for b in (default_repo, projects_root)):
        raise error_cls(f"Sandbox blocked project outside workspace root: {resolved_path}")
    if not resolved_path.is_dir():
        raise error_cls(f"Project directory does not exist: {resolved_path}")
    return resolved_key, resolved_path
