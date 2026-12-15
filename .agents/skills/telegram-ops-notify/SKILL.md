---
name: telegram-ops-notify
description: Mandatory owner notification contract over Telegram on every task success or failure, formatting rules, effort ladder, and safe-fs-mcp guardrails.
---
# Telegram Ops Notify & Guardrail Contract (`telegram-ops-notify`)

## 1. Mandatory Owner Notification Rule
- **ALWAYS inform the owner over Telegram on ANY task success OR failure** — never silently drop errors, timeouts, or partial completions.
- Deliver **ONE compact, high-signal Telegram HTML card** (never multi-message spam), referencing the originating `/agygo` `message_id` when triggered via `telegram_relay`.
- Every notification MUST pass through `tools/tg_agy_relay/formatter.py` using persistent formatting rules.

## 2. Persistent Telegram Formatting Rules
- Config stack (lowest -> highest precedence):
  1. `tools/tg_agy_relay/telegram_rules.json` (canonical defaults)
  2. `C:\Users\saura\.madhu_master\tg_relay_rules.json` (host override)
  3. `.shared/tg_relay_rules.json` (workspace override)
- Enforced invariants:
  - `omit_redundant_timestamps: true` (strip top/bottom timestamps and runner UTC timestamps; Telegram renders message timestamps natively. Note: reply-quote context sent *into* AGY retains original IST timestamp).
  - `max_chars: 3600` hard cap with balanced Telegram HTML tag preservation.
  - Convert Markdown tables, `#` headings, `**bold**`, and fenced code blocks into valid Telegram HTML (`<b>`, `<i>`, `<code>`, `<pre>`, `<blockquote expandable>`).
  - Strip ANSI codes and CI/Gradle noise lines (`trim_low_value_patterns`).

## 3. Tiered Effort Ladder
- **`xhigh`**: Initial greenfield architecture, multi-package setups, or foundational security/bridge design (never silently downgrade).
- **`high`**: Post-setup integration, cross-module Android features, or migrations.
- **`medium` / `low`**: Scoped bugfixes, formatting updates, docs, or single-module tweaks.
- Deterministic checks/scripts/API queries run at **`0%` LLM quota** (`DryRunExecutor`, `LocalScriptExecutor`, Python tools).

## 4. `safe-fs-mcp` Guardrail Policy
- Enforce active mode via `/guard [status|ro|safe_write|code_repo]` (`tools/safe_fs_mcp/`):
  - **`safe_write`** (default for Desktop / Personal): `safe_list`, `safe_read`, `safe_stat`, `safe_policy_status`, `safe_write_new` (create-only `O_EXCL`, never overwrites), `safe_archive` (moves to `_old/`).
  - **`code_repo`**: Explicitly allowlisted Git repositories only (still archive-only, zero delete tool).
  - **`ro`**: Read-only inspection tools only.
- **Zero delete tool exists anywhere in `safe-fs-mcp`**, and immutable denylist paths (`.madhu_keystores`, `notify.env`, `*.p12`, `*.key`, `*.pem`, `.ssh`, `Windows`, `System32`, `AppData`) are always blocked.
