"""Stdlib-only Telegram answering bot relay, CEO Ask-Compiler, Job ID index, and HTML sanitizer."""

from .ask_compiler import (
    DEFAULT_RELAY_MODE,
    VALID_RELAY_MODES,
    CompiledAsk,
    compile_ask_stage1,
    detect_repo_signals,
    format_ceo_ask_card_html,
    matches_ask_identifier,
    normalize_repo_key,
)
from .b1_contract import B1_DELIVERY_CONTRACT_LINES, build_three_part_sections, extract_three_part_from_text, validate_push_safety
from .buffer_store import (
    STATE_AWAITING_CONFIRM, STATE_BUFFERING, STATE_COMPILING, STATE_IDLE,
    STATE_RUNNING, STATE_STAGED, STATE_SUBMITTED,
    BufferError, BufferStore, extract_attachment_specs, extract_reply_context, format_ist_timestamp,
)
from .executors import DryRunExecutor, ExecutionRequest, ExecutionResult, LocalScriptExecutor, OutboxAgyExecutor, RelayExecutor
from .formatter import (
    APP_DISPLAY_NAMES, esc, extract_app_changes_from_text, format_app_changelog_html,
    format_relay_card, markdown_to_telegram_html, strip_html_tags,
)
from .help_renderer import (
    AGY_COMMAND_SPEC, AGY_SUBCOMMANDS, GUARD_COMMAND_SPEC,
    get_default_relay_registry, parse_help_request, render_help,
)
from .job_registry import JobRegistry, make_job_id, normalize_job_status
from .manager import LEGACY_RELAY_ALIASES, RelayManager, RelayResponse, get_free_ram_gb
from .repo_menu import (
    REPO_CHANNELS,
    REPO_COMMAND_SPEC,
    RepoCallbackResult,
    build_channel_actions_keyboard,
    build_channel_picker_keyboard,
    handle_repo_callback,
    render_channel_card_html,
    render_copy_link_html,
    render_repo_command,
    render_repo_home_html,
)
from .rules import TelegramRules, load_rules, normalize_effort, sanitize_filename, save_workspace_rules
from .usage_delta import compute_batch_usage_delta, format_batch_usage_footer, get_baseline_for_batch, parse_usage_snapshot, record_usage_snapshot

__all__ = [
    "AGY_COMMAND_SPEC", "AGY_SUBCOMMANDS", "APP_DISPLAY_NAMES", "B1_DELIVERY_CONTRACT_LINES",
    "BufferError", "BufferStore", "CompiledAsk", "DEFAULT_RELAY_MODE",
    "DryRunExecutor", "ExecutionRequest", "ExecutionResult",
    "GUARD_COMMAND_SPEC", "JobRegistry", "LEGACY_RELAY_ALIASES", "LocalScriptExecutor",
    "OutboxAgyExecutor", "REPO_CHANNELS", "REPO_COMMAND_SPEC", "RelayExecutor", "RelayManager", "RelayResponse",
    "RepoCallbackResult", "STATE_AWAITING_CONFIRM", "STATE_BUFFERING", "STATE_COMPILING", "STATE_IDLE",
    "STATE_RUNNING", "STATE_STAGED", "STATE_SUBMITTED", "TelegramRules", "VALID_RELAY_MODES",
    "build_channel_actions_keyboard", "build_channel_picker_keyboard", "build_three_part_sections",
    "compile_ask_stage1", "compute_batch_usage_delta",
    "detect_repo_signals", "esc", "extract_app_changes_from_text",
    "extract_attachment_specs", "extract_reply_context", "extract_three_part_from_text",
    "format_app_changelog_html", "format_batch_usage_footer", "format_ceo_ask_card_html",
    "format_ist_timestamp", "format_relay_card", "get_baseline_for_batch",
    "get_default_relay_registry", "get_free_ram_gb", "handle_repo_callback", "load_rules", "make_job_id",
    "markdown_to_telegram_html", "matches_ask_identifier", "normalize_effort",
    "normalize_job_status", "normalize_repo_key", "parse_help_request",
    "parse_usage_snapshot", "record_usage_snapshot", "render_channel_card_html",
    "render_copy_link_html", "render_help", "render_repo_command", "render_repo_home_html",
    "sanitize_filename", "save_workspace_rules", "strip_html_tags", "validate_push_safety",
]
