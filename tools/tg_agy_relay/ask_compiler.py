"""Stage 1 deterministic CEO Ask-Compiler & cross-repo mismatch detector (0% LLM quota)."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .formatter import esc, format_relay_card
from .job_registry import make_job_id
from .rules import TelegramRules, load_rules

VALID_RELAY_MODES = ("ceo", "direct")
DEFAULT_RELAY_MODE = "ceo"

_TEXT_ATT_EXTS = frozenset({".txt", ".log", ".md", ".json", ".xml", ".kt", ".java", ".py", ".gradle", ".kts", ".csv"})
_MAX_SNIPPET_BYTES = 16384

_REPO_SIGNALS: tuple[tuple[str, tuple[re.Pattern[str], ...]], ...] = (
    ("madhu-qr", (re.compile(r"\bmadhu[-_ ]?qr\b", re.I), re.compile(r"fossrevive\.qr\b", re.I))),
    (
        "madhu-assistant",
        (
            re.compile(r"\bmadhu[-_ ]?assistant\b", re.I),
            re.compile(r"fossrevive\.assistant\b", re.I),
            re.compile(r"\bassistant\s+manager\b", re.I),
        ),
    ),
    ("madhu-stt", (re.compile(r"\bmadhu[-_ ]?stt\b", re.I), re.compile(r"fossrevive\.stt\b", re.I))),
    ("madhu-toggles", (re.compile(r"\bmadhu[-_ ]?toggles\b", re.I), re.compile(r"fossrevive\.toggles\b", re.I))),
    (
        "madhu-db-viewer",
        (
            re.compile(r"\bmadhu[-_ ]?db[-_ ]?viewer\b", re.I),
            re.compile(r"fossrevive\.dbviewer\b", re.I),
            re.compile(r"\bdb[-_ ]?viewer\b", re.I),
        ),
    ),
    (
        "madhumangal",
        (
            re.compile(r"\bmadhumangal\b", re.I),
            re.compile(r"fossrevive\.madhumangal\b", re.I),
            re.compile(r"\bcom\.madhumangal\b", re.I),
            re.compile(r"\btranscribe\b", re.I),
        ),
    ),
)

_MULTI_APP_RE = re.compile(r"\b(?:all\s+apps|every\s+app|companion\s+apps|all\s+companion)\b", re.I)
_RELEASE_INTENT_RE = re.compile(r"\b(?:fdroid\s+release|publish\s+release|merge\s+to\s+main|push\s+to\s+main)\b", re.I)


@dataclass(frozen=True)
class CompiledAsk:
    """Deterministic Stage 1 CEO Ask Syntax representation."""

    ask_id: str
    job_id: str
    session_id: str
    target_repos: tuple[str, ...]
    primary_repo: str
    detected_repos: tuple[str, ...]
    objective: str
    guard_mode: str
    effort: str
    open_doubts: tuple[str, ...] = field(default_factory=tuple)
    repo_mismatch: bool = False
    multi_app: bool = False
    ceo_answers: tuple[str, ...] = field(default_factory=tuple)
    attachments_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        """Serialize CompiledAsk to a JSON-compatible dictionary."""
        data = asdict(self)
        for k in ("target_repos", "detected_repos", "open_doubts", "ceo_answers"):
            data[k] = list(data[k])
        return data


def normalize_repo_key(raw_key: str | None) -> str:
    """Normalize a project key or path suffix into canonical app repo slug."""
    cleaned = (raw_key or "madhumangal").strip().replace("\\", "/").strip("/").split("/")[-1].lower()
    if cleaned in ("", "transcribe", "madhumangal", "com.madhumangal", "fossrevive.madhumangal"):
        return "madhumangal"
    for canonical, patterns in _REPO_SIGNALS:
        if cleaned == canonical or any(p.search(cleaned) for p in patterns):
            return canonical
    return cleaned


def _read_attachment_snippets(session: dict[str, Any]) -> list[str]:
    snippets: list[str] = []
    stage_raw = str(session.get("staged_dir") or "").strip()
    stage_dir = Path(stage_raw) if stage_raw else None
    for att in session.get("attachments") or []:
        if not isinstance(att, dict):
            continue
        for k in ("original_name", "stored_name"):
            val = str(att.get(k) or "").strip()
            if val:
                snippets.append(val)
        if stage_dir is None:
            continue
        stored = str(att.get("stored_name") or "").strip()
        if not stored or Path(stored).suffix.lower() not in _TEXT_ATT_EXTS:
            continue
        att_path = stage_dir / "attachments" / stored
        if att_path.is_file():
            try:
                raw = att_path.read_bytes()[:_MAX_SNIPPET_BYTES]
                snippets.append(raw.decode("utf-8", errors="replace"))
            except OSError:
                continue
    return snippets


def detect_repo_signals(texts: list[str]) -> tuple[list[str], bool]:
    """Scan texts/filenames/snippets for known Madhu app/package signals and multi-app phrases."""
    combined = "\n".join(t for t in texts if t)
    detected: list[str] = []
    for canonical, patterns in _REPO_SIGNALS:
        if any(p.search(combined) for p in patterns):
            detected.append(canonical)
    multi_app = bool(_MULTI_APP_RE.search(combined))
    return detected, multi_app


def _build_objective(items: list[dict[str, Any]], attachments: list[dict[str, Any]], ceo_answers: list[str]) -> str:
    parts: list[str] = []
    for it in items:
        txt = str(it.get("text") or "").strip()
        if txt:
            parts.append(" ".join(txt.split()))
        elif isinstance(it.get("reply_context"), dict):
            qtxt = str(it["reply_context"].get("quote_text") or it["reply_context"].get("text") or "").strip()
            if qtxt:
                parts.append(f"[Quote] {' '.join(qtxt.split())}")
    joined = " | ".join(parts)
    if not joined and attachments:
        names = ", ".join(str(a.get("stored_name") or "file") for a in attachments[:3])
        joined = f"Inspect {len(attachments)} staged attachment(s): {names}"
    if len(joined) > 260:
        joined = joined[:257].rstrip() + "..."
    if ceo_answers:
        latest = " ".join(str(ceo_answers[-1]).split())[:140]
        joined = f"{joined} | CEO Answer: {latest}" if joined else f"CEO Answer: {latest}"
    return joined or "(empty objective)"


def compile_ask_stage1(
    session: dict[str, Any],
    *,
    guard_mode: str,
    effort: str | None = None,
) -> CompiledAsk:
    """Run Stage 1 deterministic local pre-compiler on a staged session (0% LLM quota)."""
    session_id = str(session.get("session_id") or "unknown")
    job_id = str(session.get("job_id") or make_job_id(session_id))
    ask_id = str(session.get("ask_id") or job_id)
    primary_repo = normalize_repo_key(str(session.get("project_key") or "madhumangal"))
    items = [it for it in (session.get("items") or []) if isinstance(it, dict)]
    attachments = [a for a in (session.get("attachments") or []) if isinstance(a, dict)]
    ceo_answers = [str(a).strip() for a in (session.get("ceo_answers") or []) if str(a).strip()]

    scan_texts: list[str] = []
    for it in items:
        if it.get("text"):
            scan_texts.append(str(it["text"]))
        rc = it.get("reply_context")
        if isinstance(rc, dict):
            scan_texts.append(str(rc.get("quote_text") or rc.get("text") or ""))
    scan_texts.extend(_read_attachment_snippets(session))
    scan_texts.extend(ceo_answers)

    detected, multi_app = detect_repo_signals(scan_texts)
    external_signals = [r for r in detected if r != primary_repo]
    repo_mismatch = bool(external_signals)

    doubts: list[str] = []
    if external_signals:
        ext_str = ", ".join(external_signals)
        if primary_repo not in detected:
            doubts.append(
                f"Repo mismatch: target is `{primary_repo}` but payload references `{ext_str}`. "
                f"Switch target repo or halt with `BLOCKED_EXTERNAL_REPO`."
            )
        else:
            doubts.append(
                f"Cross-repo signals (`{ext_str}`) inside `{primary_repo}` task — enforce `BLOCKED_EXTERNAL_REPO` "
                f"(never duplicate/bypass companion apps inside `{primary_repo}`)."
            )
    if multi_app:
        doubts.append(
            f"Multi-app phrase detected while target is `{primary_repo}` — confirm exact per-repo scope before execution."
        )

    objective = _build_objective(items, attachments, ceo_answers)
    text_len = sum(len(str(it.get("text") or "").strip()) for it in items)
    if text_len < 8 and not attachments and not ceo_answers:
        doubts.append("Objective is very brief (<8 chars) — refine via `/agy answer <text>` or confirm.")

    combined_text = "\n".join(scan_texts)
    if _RELEASE_INTENT_RE.search(combined_text):
        doubts.append("Release/main-branch wording detected — confirm branch-only B1 push policy.")

    target_repos = [primary_repo]
    for sig in external_signals:
        if sig not in target_repos:
            target_repos.append(sig)

    return CompiledAsk(
        ask_id=ask_id,
        job_id=job_id,
        session_id=session_id,
        target_repos=tuple(target_repos),
        primary_repo=primary_repo,
        detected_repos=tuple(detected),
        objective=objective,
        guard_mode=guard_mode,
        effort=effort or str(session.get("effort") or "medium"),
        open_doubts=tuple(doubts),
        repo_mismatch=repo_mismatch,
        multi_app=multi_app,
        ceo_answers=tuple(ceo_answers),
        attachments_count=len(attachments),
    )


def format_ceo_ask_card_html(ask: CompiledAsk, rules: TelegramRules | None = None) -> str:
    """Render compact CEO Ask Syntax card for AWAITING_CONFIRM state."""
    cfg = rules or load_rules(host_override_path=None)
    badge = "⚠️" if ask.open_doubts else "🧭"
    title = "CEO Ask Compiled (Awaiting Confirm)"
    repos_label = ", ".join(ask.target_repos)
    if ask.repo_mismatch and len(ask.target_repos) > 1:
        repos_label = f"{ask.primary_repo} (signals: {', '.join(r for r in ask.target_repos if r != ask.primary_repo)})"

    fields = [
        ("ASK_ID", ask.ask_id),
        ("TARGET_REPOS", repos_label),
        ("GUARD_MODE", ask.guard_mode),
        ("Effort", ask.effort),
    ]
    if ask.attachments_count:
        fields.append(("Attachments", str(ask.attachments_count)))

    doubts_md = (
        "\n".join(f"- {d}" for d in ask.open_doubts)
        if ask.open_doubts
        else "- None (clear to confirm)"
    )
    summary_parts = [
        f"**OBJECTIVE:** {ask.objective}",
        f"**OPEN_DOUBTS:**\n{doubts_md}",
    ]
    if ask.ceo_answers:
        ans_lines = "\n".join(f"- #{i}: {ans}" for i, ans in enumerate(ask.ceo_answers, 1))
        summary_parts.append(f"**CEO_ANSWERS:**\n{ans_lines}")

    return format_relay_card(
        badge,
        title,
        fields=fields,
        summary="\n\n".join(summary_parts),
        next_action=f"Send /agy confirm {ask.ask_id} to run, /agy answer <text> to clarify, or /agy cancel.",
        rules=cfg,
    )


def matches_ask_identifier(query: str, session: dict[str, Any]) -> bool:
    """Return True if query matches ask_id, job_id, session_id, or 6-hex suffix."""
    q = (query or "").strip().lower()
    if not q:
        return True
    ask_id = str(session.get("ask_id") or "").lower()
    job_id = str(session.get("job_id") or "").lower()
    session_id = str(session.get("session_id") or "").lower()
    candidates = {c for c in (ask_id, job_id, session_id) if c}
    if job_id.startswith("j-"):
        hex6 = job_id[2:]
        candidates.update({hex6, f"ask-{hex6}"})
    return q in candidates or (len(q) >= 4 and session_id.endswith(q))
