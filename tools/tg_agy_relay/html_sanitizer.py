"""Low-level Telegram HTML escaping, ANSI stripping, tag balancing, and safe truncation."""

from __future__ import annotations

import html
import re
from typing import Any

_ANSI_CSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_ANSI_OSC_RE = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_ANSI_ESC_RE = re.compile(r"\x1b[@-Z\\-_]")
_HTML_TOKEN_RE = re.compile(r"(</?[a-zA-Z][a-zA-Z0-9]*(?:\s[^>]*)?>|&[a-zA-Z0-9#]+;|[^<&]+|<|&)")
_OPEN_TAG_RE = re.compile(r"^<([a-zA-Z][a-zA-Z0-9]*)(?:\s[^>]*)?>$")
_CLOSE_TAG_RE = re.compile(r"^</([a-zA-Z][a-zA-Z0-9]*)\s*>$")
_ALLOWED_OUT_TAGS = frozenset(
    {"b", "strong", "i", "em", "u", "ins", "s", "strike", "del", "code", "pre", "blockquote", "a"}
)
_KNOWN_ENTITY_RE = re.compile(r"^&(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);$")


def esc(value: Any) -> str:
    """Escape text for safe Telegram HTML parse mode."""
    return html.escape(str(value if value is not None else ""), quote=True)


def strip_ansi(text: str) -> str:
    """Remove ANSI escape sequences and normalize carriage returns."""
    cleaned = _ANSI_OSC_RE.sub("", text or "")
    cleaned = _ANSI_CSI_RE.sub("", cleaned)
    cleaned = _ANSI_ESC_RE.sub("", cleaned)
    return cleaned.replace("\r\n", "\n").replace("\r", "")


def escape_untrusted_segment(segment: str) -> str:
    """Escape raw <, >, & outside recognized safe entities."""
    out: list[str] = []
    idx = 0
    while idx < len(segment):
        ch = segment[idx]
        if ch == "<":
            out.append("&lt;")
            idx += 1
        elif ch == ">":
            out.append("&gt;")
            idx += 1
        elif ch == "&":
            semi = segment.find(";", idx, idx + 12)
            if semi != -1 and _KNOWN_ENTITY_RE.match(segment[idx : semi + 1]):
                out.append(segment[idx : semi + 1])
                idx = semi + 1
            else:
                out.append("&amp;")
                idx += 1
        else:
            out.append(ch)
            idx += 1
    return "".join(out)


def strip_html_tags(text: str) -> str:
    """Plain-text fallback representation of Telegram HTML."""
    return html.unescape(re.sub(r"<[^>]+>", "", text or ""))


def balance_and_truncate_html(text: str, max_chars: int) -> str:
    """Guarantee strictly balanced allowed Telegram HTML tags and <= max_chars."""
    if max_chars <= 0:
        return ""
    tokens = _HTML_TOKEN_RE.findall(text or "")
    stack: list[str] = []
    balanced: list[str] = []
    for tok in tokens:
        om = _OPEN_TAG_RE.match(tok)
        cm = _CLOSE_TAG_RE.match(tok)
        if om:
            tag = om.group(1).lower()
            if tag in _ALLOWED_OUT_TAGS:
                balanced.append(tok)
                stack.append(tag)
            else:
                balanced.append(esc(tok))
        elif cm:
            tag = cm.group(1).lower()
            if tag in _ALLOWED_OUT_TAGS and stack and tag in stack:
                while stack:
                    top = stack.pop()
                    balanced.append(f"</{top}>")
                    if top == tag:
                        break
            elif tag not in _ALLOWED_OUT_TAGS:
                balanced.append(esc(tok))
        elif tok == "<":
            balanced.append("&lt;")
        elif tok == "&":
            balanced.append("&amp;")
        else:
            balanced.append(tok)
    while stack:
        balanced.append(f"</{stack.pop()}>")

    full = "".join(balanced)
    if len(full) <= max_chars:
        return full

    suffix = "..."
    out: list[str] = []
    t_stack: list[str] = []
    cur = 0

    def _close_len(st: list[str]) -> int:
        return sum(len(f"</{t}>") for t in st)

    for tok in _HTML_TOKEN_RE.findall(full):
        om = _OPEN_TAG_RE.match(tok)
        cm = _CLOSE_TAG_RE.match(tok)
        if om:
            tag = om.group(1).lower()
            if cur + len(tok) + len(f"</{tag}>") + _close_len(t_stack) + len(suffix) > max_chars:
                break
            out.append(tok)
            cur += len(tok)
            t_stack.append(tag)
        elif cm:
            tag = cm.group(1).lower()
            if t_stack and t_stack[-1] == tag:
                if cur + len(tok) > max_chars:
                    break
                out.append(tok)
                cur += len(tok)
                t_stack.pop()
        elif tok.startswith("&") and tok.endswith(";"):
            if cur + len(tok) + _close_len(t_stack) + len(suffix) > max_chars:
                break
            out.append(tok)
            cur += len(tok)
        else:
            budget = max_chars - cur - _close_len(t_stack) - len(suffix)
            if budget <= 0:
                break
            chunk = tok[:budget]
            out.append(chunk)
            cur += len(chunk)
            if len(chunk) < len(tok):
                break

    closing = "".join(f"</{t}>" for t in reversed(t_stack))
    result = "".join(out).rstrip() + suffix + closing
    if len(result) > max_chars:
        allowed = max(0, max_chars - len(suffix) - len(closing))
        result = "".join(out)[:allowed].rstrip() + suffix + closing
    return result
