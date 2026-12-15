"""Telegram-friendly Markdown-to-HTML sanitizer, timestamp trimmer, and card formatter."""

from __future__ import annotations

import re

from .html_sanitizer import (
    balance_and_truncate_html,
    esc,
    escape_untrusted_segment,
    strip_ansi,
    strip_html_tags,
)
from .rules import TelegramRules, load_rules

_RUNNER_TS_PREFIX_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z\s*")
_LEADING_BRACKET_TS_RE = re.compile(
    r"^\[\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:\s*(?:IST|UTC))?\]\s*"
)
_STANDALONE_TS_LINE_RE = re.compile(
    r"^(?:(?:timestamp|generated(?:\s+at)?|updated(?:\s+at)?|built\s+at|report\s+time|time|at)\s*:\s*)?"
    r"(?:\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:\s*(?:Z|[+-]\d{2}:?\d{2}|IST|UTC))?"
    r"|\d{1,2}:\d{2}(?::\d{2})?\s*(?:AM|PM)?\s*(?:IST|UTC))$",
    re.IGNORECASE,
)
_TRAILING_TS_BADGE_RE = re.compile(
    r"\s*[|•—-]\s*\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:\s*(?:Z|IST|UTC))?\s*$",
    re.IGNORECASE,
)

_FENCE_RE = re.compile(r"```([A-Za-z0-9_+-]*)\n(.*?)```", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_MD_LINK_RE = re.compile(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)")
_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")
_MD_BOLD_RE = re.compile(r"\*\*(.+?)\*\*|__(.+?)__")
_MD_ITALIC_RE = re.compile(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)")
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?(?:\s*\|\s*:?-{2,}:?)*\s*\|?\s*$")

_ALLOWED_HTML_TAG_RE = re.compile(
    r"<(?P<close>/)?(?P<tag>b|strong|i|em|u|ins|s|strike|del|code|pre|blockquote|a)"
    r"(?P<attrs>(?:\s+(?:expandable|href=\"(?:https?|tg)://[^\"\s<>]+\"|href='(?:https?|tg)://[^'\s<>]+'|class=\"language-[A-Za-z0-9_+-]+\"))*)?>",
    re.IGNORECASE,
)

__all__ = [
    "balance_and_truncate_html",
    "esc",
    "format_relay_card",
    "markdown_to_telegram_html",
    "strip_ansi",
    "strip_html_tags",
    "strip_redundant_timestamps",
    "trim_low_value_text",
]


def _compile_noise_patterns(rules: TelegramRules) -> tuple[re.Pattern[str], ...]:
    compiled: list[re.Pattern[str]] = []
    for raw in rules.trim_low_value_patterns:
        try:
            compiled.append(re.compile(raw, re.IGNORECASE))
        except re.error:
            continue
    return tuple(compiled)


def strip_redundant_timestamps(text: str) -> str:
    """Strip runner ISO prefixes and standalone top/bottom timestamp lines."""
    lines = [_RUNNER_TS_PREFIX_RE.sub("", ln) for ln in (text or "").splitlines()]
    lines = [_LEADING_BRACKET_TS_RE.sub("", ln) for ln in lines]
    kept: list[str] = []
    for idx, ln in enumerate(lines):
        s = ln.strip()
        if _STANDALONE_TS_LINE_RE.match(s) and (
            idx < 3
            or idx >= len(lines) - 3
            or s.lower().startswith(("timestamp:", "generated", "updated", "built at:", "report time:"))
        ):
            continue
        kept.append(_TRAILING_TS_BADGE_RE.sub("", ln))
    return "\n".join(kept).strip()


def trim_low_value_text(text: str, rules: TelegramRules) -> str:
    """Remove noise lines configured in persistent rules and collapse blank lines."""
    noise_res = _compile_noise_patterns(rules)
    out: list[str] = []
    blank_run = 0
    for raw in (text or "").splitlines():
        line = _RUNNER_TS_PREFIX_RE.sub("", raw).rstrip()
        if any(p.search(line.strip()) for p in noise_res):
            continue
        if not line.strip():
            blank_run += 1
            if blank_run <= 1:
                out.append("")
            continue
        blank_run = 0
        out.append(line)
    return "\n".join(out).strip()


def _parse_table_row(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _format_markdown_table(table_lines: list[str]) -> str:
    if len(table_lines) < 2:
        return "\n".join(table_lines)
    headers = _parse_table_row(table_lines[0])
    rows = [_parse_table_row(ln) for ln in table_lines[2:]]
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        return " | ".join(f"<b>{esc(h)}</b>" for h in headers if h)

    rendered: list[str] = []
    for row in rows:
        padded = row + [""] * max(0, len(headers) - len(row))
        if len(headers) == 2 and headers[0].lower() in ("field", "key", "item", "metric", "setting"):
            rendered.append(f"• <b>{esc(padded[0])}:</b> {esc(padded[1])}")
        else:
            lead = esc(padded[0] or "-")
            rest = [
                f"{esc(headers[i] or f'Col{i+1}')}: <code>{esc(padded[i])}</code>"
                for i in range(1, len(headers))
                if padded[i]
            ]
            rendered.append(f"• <b>{lead}</b>" + (f" — {' • '.join(rest)}" if rest else ""))
    return "\n".join(rendered)


def _stash_token(store: list[str], html_snippet: str) -> str:
    token = f"\x00TGR{len(store)}\x00"
    store.append(html_snippet)
    return token


def _format_inline_md(line: str, store: list[str]) -> str:
    escaped = escape_untrusted_segment(line)
    escaped = _MD_BOLD_RE.sub(
        lambda m: f"{_stash_token(store, '<b>')}{m.group(1) or m.group(2)}{_stash_token(store, '</b>')}",
        escaped,
    )
    escaped = _MD_ITALIC_RE.sub(
        lambda m: f"{_stash_token(store, '<i>')}{m.group(1)}{_stash_token(store, '</i>')}",
        escaped,
    )
    return escaped


def _convert_line_markdown(
    text: str,
    rules: TelegramRules,
    store: list[str],
    *,
    allow_existing_html: bool,
) -> str:
    if allow_existing_html:
        def _keep_allowed_tag(m: re.Match[str]) -> str:
            close = m.group("close") or ""
            tag = m.group("tag").lower()
            attrs = m.group("attrs") or ""
            if tag == "a" and not close and "href=" not in attrs.lower():
                return esc(m.group(0))
            if tag == "blockquote" and not close and "expandable" in attrs.lower():
                return _stash_token(store, "<blockquote expandable>")
            return _stash_token(store, f"<{close}{tag}{attrs if not close else ''}>")

        text = _ALLOWED_HTML_TAG_RE.sub(_keep_allowed_tag, text)

    text = _MD_LINK_RE.sub(
        lambda m: _stash_token(store, f'<a href="{esc(m.group(2))}">{esc(m.group(1))}</a>'),
        text,
    )

    lines = text.splitlines()
    processed_lines: list[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if rules.convert_markdown_tables and "|" in line and i + 1 < len(lines) and _TABLE_SEP_RE.match(lines[i + 1]):
            tbl = [line, lines[i + 1]]
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                tbl.append(lines[i])
                i += 1
            processed_lines.append(_stash_token(store, _format_markdown_table(tbl)))
            continue

        if line.lstrip().startswith("> ") or line.strip() == ">":
            quote_lines: list[str] = []
            while i < len(lines) and (lines[i].lstrip().startswith("> ") or lines[i].strip() == ">"):
                quote_lines.append(_format_inline_md(lines[i].lstrip()[1:].lstrip(), store))
                i += 1
            processed_lines.append(
                _stash_token(store, "<blockquote>") + "\n".join(quote_lines) + _stash_token(store, "</blockquote>")
            )
            continue

        hm = _MD_HEADING_RE.match(line.strip())
        if hm:
            heading_txt = _format_inline_md(hm.group(2).strip(), store)
            processed_lines.append(_stash_token(store, "<b>") + heading_txt + _stash_token(store, "</b>"))
            i += 1
            continue

        processed_lines.append(_format_inline_md(line, store))
        i += 1
    return "\n".join(processed_lines)


def markdown_to_telegram_html(
    raw_text: str,
    rules: TelegramRules | None = None,
    *,
    allow_existing_html: bool = True,
) -> str:
    """Convert Markdown/plain/mixed text to clean, bounded Telegram HTML."""
    cfg = rules or load_rules(host_override_path=None)
    cleaned = strip_ansi(raw_text)
    store: list[str] = []

    def _stash_fence(m: re.Match[str]) -> str:
        raw_lines = m.group(2).strip("\n").splitlines()
        code_body = "\n".join(_RUNNER_TS_PREFIX_RE.sub("", ln) for ln in raw_lines)
        return _stash_token(store, f"<pre>{esc(code_body)}</pre>")

    cleaned = _FENCE_RE.sub(_stash_fence, cleaned)
    cleaned = _INLINE_CODE_RE.sub(lambda m: _stash_token(store, f"<code>{esc(m.group(1))}</code>"), cleaned)
    if cfg.omit_redundant_timestamps:
        cleaned = strip_redundant_timestamps(cleaned)
    cleaned = trim_low_value_text(cleaned, cfg)
    converted = _convert_line_markdown(cleaned, cfg, store, allow_existing_html=allow_existing_html)

    for idx in range(len(store) - 1, -1, -1):
        converted = converted.replace(f"\x00TGR{idx}\x00", store[idx])

    return balance_and_truncate_html(converted.strip(), cfg.max_chars)


def format_relay_card(
    badge: str,
    title: str,
    *,
    fields: list[tuple[str, str]] | None = None,
    summary: str = "",
    details: str = "",
    next_action: str = "",
    rules: TelegramRules | None = None,
) -> str:
    """Render one compact Telegram HTML notification card with optional expandable details."""
    cfg = rules or load_rules(host_override_path=None)
    blocks: list[str] = [f"{badge} <b>{esc(title)}</b>"]

    if fields:
        kv = [f"<b>{esc(k)}:</b> <code>{esc(v)}</code>" for k, v in fields if v]
        if kv:
            blocks.append("\n".join(kv))
    if summary.strip():
        blocks.append(markdown_to_telegram_html(summary, rules=cfg))
    if details.strip():
        det_html = markdown_to_telegram_html(details, rules=cfg)
        if det_html:
            line_count = det_html.count("\n") + 1
            if cfg.use_expandable_blockquote and (
                line_count >= cfg.expandable_min_lines or len(det_html) >= cfg.expandable_min_chars
            ):
                safe_inner = re.sub(r"</?blockquote(?:\s+expandable)?>", "", det_html)
                blocks.append(f"<blockquote expandable>{safe_inner}</blockquote>")
            else:
                blocks.append(det_html)
    if next_action.strip():
        blocks.append(f"<b>Next:</b> {esc(next_action.strip())}")

    return balance_and_truncate_html("\n\n".join(blocks), cfg.max_chars)
