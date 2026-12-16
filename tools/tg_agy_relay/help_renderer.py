"""DRY auto-generated Telegram/CLI help renderer driven by COMMAND_REGISTRY metadata."""

from __future__ import annotations

from typing import Any

from .formatter import esc, format_relay_card, strip_html_tags
from .rules import TelegramRules, load_rules

_HELP_FLAGS = frozenset({"help", "-h", "--help"})

AGY_SUBCOMMANDS: list[dict[str, str]] = [
    {
        "name": "ready",
        "args": "[project] [effort]",
        "description": "Open persistent intake buffer without early execution",
        "example": "/agy ready madhumangal xhigh",
    },
    {
        "name": "set",
        "args": "",
        "description": "Validate and stage buffered text, replies, and files",
        "example": "/agy set",
    },
    {
        "name": "go",
        "args": "[--fast] [effort]",
        "description": "Stage & compile CEO ask (or submit immediately with --fast / direct mode)",
        "example": "/agy go --fast high",
    },
    {
        "name": "confirm",
        "args": "[job_id]",
        "description": "Approve an AWAITING_CONFIRM CEO ask and submit to executor",
        "example": "/agy confirm J-43847a",
    },
    {
        "name": "answer",
        "args": "<text>",
        "description": "Append CEO clarification to an awaiting ask and re-compile",
        "example": "/agy answer Target madhu-qr only",
    },
    {
        "name": "mode",
        "args": "[ceo|direct]",
        "description": "View or toggle default confirmation mode (default: ceo)",
        "example": "/agy mode direct",
    },
    {
        "name": "status",
        "args": "",
        "description": "Show live relay buffer, guard mode, and free RAM",
        "example": "/agy status",
    },
    {
        "name": "cancel",
        "args": "",
        "description": "Archive staged artifacts safely and reset buffer to IDLE",
        "example": "/agy cancel",
    },
    {
        "name": "job",
        "args": "<id>",
        "description": "Inspect Job ID (J-xxxxxx or task_id) summary and 3-part outcome",
        "example": "/agy job J-43847a",
    },
    {
        "name": "jobs",
        "args": "[n]",
        "description": "List last N jobs (default 8, max 20) with status and elapsed time",
        "example": "/agy jobs 10",
    },
    {
        "name": "help",
        "args": "[subcmd]",
        "description": "Show /agy subcommands or detailed help for one subcommand",
        "example": "/agy help job",
    },
]

AGY_COMMAND_SPEC: dict[str, Any] = {
    "command": "agy",
    "aliases": ["agyready", "agyset", "agygo", "agycancel", "agystatus"],
    "category": "AGY Relay",
    "args": "<ready|set|go|confirm|answer|mode|status|cancel|job|jobs|help>",
    "usage": "/agy <subcommand> [args]",
    "example": "/agy ready madhumangal high",
    "description": "Unified AGY relay buffer, submission, and Job ID lookup",
    "voice_hints": ["agy ready", "agy go", "agy status", "agy job"],
    "requires_confirm": False,
    "subcommands": AGY_SUBCOMMANDS,
}

GUARD_COMMAND_SPEC: dict[str, Any] = {
    "command": "guard",
    "aliases": [],
    "category": "AGY Relay",
    "args": "[status|ro|safe_write|code_repo]",
    "usage": "/guard [status|ro|safe_write|code_repo]",
    "example": "/guard safe_write",
    "description": "View or switch safe-fs-mcp guardrail mode",
    "voice_hints": ["guard status", "guard mode"],
    "requires_confirm": False,
}

_LEGACY_SUBCOMMAND_MAP = {
    "agyready": "ready",
    "agyset": "set",
    "agygo": "go",
    "agycancel": "cancel",
    "agystatus": "status",
}


def get_default_relay_registry() -> list[dict[str, Any]]:
    """Return minimal registry for standalone RelayManager usage without bridge."""
    return [
        AGY_COMMAND_SPEC,
        GUARD_COMMAND_SPEC,
        {
            "command": "help",
            "aliases": [],
            "category": "System",
            "args": "[command]",
            "usage": "/help [command] or /<command> help",
            "example": "/help agy",
            "description": "Show categorized command index or per-command help",
            "voice_hints": ["help", "list commands"],
            "requires_confirm": False,
        },
    ]


def find_command_entry(
    query: str,
    registry: list[dict[str, Any]],
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Resolve command (or alias, or '<cmd> <subcmd>') to (entry, subcommand_entry)."""
    tokens = [t.strip().lower().lstrip("/") for t in (query or "").split() if t.strip()]
    if not tokens:
        return None, None
    first = tokens[0].split("@")[0]
    sub_tok = tokens[1] if len(tokens) > 1 else ""

    if first in _LEGACY_SUBCOMMAND_MAP:
        sub_tok = _LEGACY_SUBCOMMAND_MAP[first]
        first = "agy"

    for entry in registry:
        cmd_name = str(entry.get("command") or "").lower()
        aliases = [str(a).lower() for a in (entry.get("aliases") or [])]
        if first == cmd_name or first in aliases:
            if sub_tok:
                for sub in entry.get("subcommands") or []:
                    if str(sub.get("name") or "").lower() == sub_tok:
                        return entry, sub
            return entry, None
    return None, None


def parse_help_request(raw_text: str, registry: list[dict[str, Any]]) -> tuple[bool, str]:
    """Detect /help [cmd], /<cmd> help|-h|--help, or /<cmd> <subcmd> help|-h|--help."""
    parts = (raw_text or "").strip().split()
    if not parts:
        return False, ""
    head = parts[0].lower().split("@")[0].lstrip("/")
    tail = [p.strip() for p in parts[1:] if p.strip()]

    if head == "help":
        if tail and tail[0].lower() == "json":
            return False, ""
        return True, " ".join(tail)

    if tail and tail[-1].lower() in _HELP_FLAGS:
        target = " ".join([head] + tail[:-1])
        entry, _ = find_command_entry(target, registry)
        if entry is not None:
            return True, target
        if head in _LEGACY_SUBCOMMAND_MAP:
            return True, head
    return False, ""


def render_help_index_html(
    registry: list[dict[str, Any]],
    *,
    version: str = "",
    rules: TelegramRules | None = None,
) -> str:
    """Render compact categorized /help index via formatter.py."""
    cfg = rules or load_rules(host_override_path=None)
    grouped: dict[str, list[str]] = {}
    for entry in registry:
        cat = str(entry.get("category") or "Commands")
        cmd = str(entry.get("command") or "")
        args = str(entry.get("args") or "").strip()
        desc = str(entry.get("description") or "").strip()
        sig = f"/{cmd} {args}".strip()
        grouped.setdefault(cat, []).append(f"• <code>{esc(sig)}</code> — {esc(desc)}")

    sections: list[str] = []
    for cat, items in grouped.items():
        sections.append(f"<b>{esc(cat)}</b>\n" + "\n".join(items))

    title = f"Bridge {version} Commands" if version else "Available Commands"
    return format_relay_card(
        "🤖",
        title,
        summary="\n\n".join(sections),
        next_action="Send `/help <cmd>` or `/<cmd> help` (e.g. `/agy help`, `/guard -h`) for usage & examples.",
        rules=cfg,
    )


def render_command_help_html(
    query: str,
    registry: list[dict[str, Any]],
    *,
    version: str = "",
    rules: TelegramRules | None = None,
) -> str:
    """Render DRY single-source help for a specific command or subcommand."""
    cfg = rules or load_rules(host_override_path=None)
    entry, sub = find_command_entry(query, registry)
    if entry is None:
        return format_relay_card(
            "❓",
            "Unknown Help Topic",
            summary=f"No command matched `{query}`.",
            next_action="Send `/help` for the full command index.",
            rules=cfg,
        )

    cmd = str(entry.get("command") or "")
    if sub is not None:
        sub_name = str(sub.get("name") or "")
        sub_args = str(sub.get("args") or "").strip()
        usage = f"/{cmd} {sub_name}" + (f" {sub_args}" if sub_args else "")
        fields = [
            ("Command", f"/{cmd} {sub_name}"),
            ("Usage", usage),
        ]
        if sub.get("example"):
            fields.append(("Example", str(sub["example"])))
        return format_relay_card(
            "📘",
            f"Help: /{cmd} {sub_name}",
            fields=fields,
            summary=str(sub.get("description") or ""),
            next_action=f"Send `/help {cmd}` to see all `/{cmd}` subcommands.",
            rules=cfg,
        )

    args = str(entry.get("args") or "").strip()
    usage = str(entry.get("usage") or (f"/{cmd} {args}".strip()))
    fields = [("Command", f"/{cmd}"), ("Usage", usage)]
    if entry.get("example"):
        fields.append(("Example", str(entry["example"])))
    aliases = [str(a) for a in (entry.get("aliases") or []) if a]
    if aliases:
        fields.append(("Aliases", ", ".join(f"/{a}" for a in aliases)))
    if entry.get("requires_confirm"):
        fields.append(("Confirm", "Destructive/state-changing action"))

    details = ""
    subs = entry.get("subcommands") or []
    if subs:
        sub_lines = [
            f"- `/{cmd} {s['name']}`" + (f" `{s['args']}`" if s.get("args") else "") + f" — {s.get('description', '')}"
            for s in subs
        ]
        details = "Subcommands:\n" + "\n".join(sub_lines)

    title = f"Help: /{cmd}" + (f" ({version})" if version else "")
    return format_relay_card(
        "📘",
        title,
        fields=fields,
        summary=str(entry.get("description") or ""),
        details=details,
        next_action=f"Try `/{cmd} help` or `/help {cmd} <subcmd>`." if subs else "",
        rules=cfg,
    )


def render_help(
    raw_text: str,
    registry: list[dict[str, Any]],
    *,
    version: str = "",
    as_html: bool = True,
    rules: TelegramRules | None = None,
) -> str:
    """Render either index or targeted per-command help in HTML or plain text."""
    matched, topic = parse_help_request(raw_text, registry)
    if matched and topic.strip():
        html_out = render_command_help_html(topic, registry, version=version, rules=rules)
    else:
        html_out = render_help_index_html(registry, version=version, rules=rules)
    return html_out if as_html else strip_html_tags(html_out)
