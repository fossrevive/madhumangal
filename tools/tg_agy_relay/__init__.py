"""Stdlib-only Telegram answering bot relay, persistent buffer, Job ID index, and HTML sanitizer."""

from .b1_contract import B1_DELIVERY_CONTRACT_LINES, build_three_part_sections, extract_three_part_from_text, validate_push_safety
from .buffer_store import (
    STATE_BUFFERING, STATE_IDLE, STATE_STAGED, STATE_SUBMITTED,
    BufferError, BufferStore, extract_attachment_specs, extract_reply_context, format_ist_timestamp,
)
from .executors import DryRunExecutor, ExecutionRequest, ExecutionResult, LocalScriptExecutor, OutboxAgyExecutor, RelayExecutor
from .formatter import esc, format_relay_card, markdown_to_telegram_html, strip_html_tags
from .help_renderer import (
    AGY_COMMAND_SPEC, AGY_SUBCOMMANDS, GUARD_COMMAND_SPEC,
    get_default_relay_registry, parse_help_request, render_help,
)
from .job_registry import JobRegistry, make_job_id, normalize_job_status
from .manager import LEGACY_RELAY_ALIASES, RelayManager, RelayResponse, get_free_ram_gb
from .rules import TelegramRules, load_rules, normalize_effort, sanitize_filename, save_workspace_rules
from .usage_delta import compute_batch_usage_delta, format_batch_usage_footer, get_baseline_for_batch, parse_usage_snapshot, record_usage_snapshot

__all__ = [
    "AGY_COMMAND_SPEC", "AGY_SUBCOMMANDS", "B1_DELIVERY_CONTRACT_LINES",
    "BufferError", "BufferStore", "DryRunExecutor", "ExecutionRequest", "ExecutionResult",
    "GUARD_COMMAND_SPEC", "JobRegistry", "LEGACY_RELAY_ALIASES", "LocalScriptExecutor",
    "OutboxAgyExecutor", "RelayExecutor", "RelayManager", "RelayResponse",
    "STATE_BUFFERING", "STATE_IDLE", "STATE_STAGED", "STATE_SUBMITTED", "TelegramRules",
    "build_three_part_sections", "compute_batch_usage_delta", "esc",
    "extract_attachment_specs", "extract_reply_context", "extract_three_part_from_text",
    "format_batch_usage_footer", "format_ist_timestamp", "format_relay_card",
    "get_baseline_for_batch", "get_default_relay_registry", "get_free_ram_gb",
    "load_rules", "make_job_id", "markdown_to_telegram_html", "normalize_effort",
    "normalize_job_status", "parse_help_request", "parse_usage_snapshot",
    "record_usage_snapshot", "render_help", "sanitize_filename",
    "save_workspace_rules", "strip_html_tags", "validate_push_safety",
]
