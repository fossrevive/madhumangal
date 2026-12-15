"""Stdlib-only Telegram answering bot relay, persistent buffer, and HTML sanitizer."""

from .buffer_store import (
    STATE_BUFFERING,
    STATE_IDLE,
    STATE_STAGED,
    STATE_SUBMITTED,
    BufferError,
    BufferStore,
    extract_attachment_specs,
    extract_reply_context,
    format_ist_timestamp,
)
from .executors import DryRunExecutor, ExecutionRequest, ExecutionResult, LocalScriptExecutor, OutboxAgyExecutor, RelayExecutor
from .formatter import esc, format_relay_card, markdown_to_telegram_html, strip_html_tags
from .manager import RelayManager, RelayResponse, get_free_ram_gb
from .rules import TelegramRules, load_rules, normalize_effort, sanitize_filename, save_workspace_rules

__all__ = [
    "BufferError",
    "BufferStore",
    "DryRunExecutor",
    "ExecutionRequest",
    "ExecutionResult",
    "LocalScriptExecutor",
    "OutboxAgyExecutor",
    "RelayExecutor",
    "RelayManager",
    "RelayResponse",
    "STATE_BUFFERING",
    "STATE_IDLE",
    "STATE_STAGED",
    "STATE_SUBMITTED",
    "TelegramRules",
    "esc",
    "extract_attachment_specs",
    "extract_reply_context",
    "format_ist_timestamp",
    "format_relay_card",
    "get_free_ram_gb",
    "load_rules",
    "markdown_to_telegram_html",
    "normalize_effort",
    "sanitize_filename",
    "save_workspace_rules",
    "strip_html_tags",
]
