---
name: telegram-ops-notify
description: Mandatory owner notification contract over Telegram on every task success or failure, formatting rules, effort ladder, B1 always-push policy, and safe-fs-mcp guardrails.
---
# Telegram Ops Notify & Guardrail Contract (`telegram-ops-notify`)

## 1. Mandatory Owner Notification Rule & 3-Part Outcome Card
- **ALWAYS inform the owner over Telegram on ANY task success OR failure** — never silently drop errors, timeouts, or partial completions.
- Deliver **ONE compact, high-signal Telegram HTML card** (never multi-message spam), referencing the originating `/agy go` `message_id` when triggered via `telegram_relay`.
- Every notification MUST pass through `tools/tg_agy_relay/formatter.py` using persistent formatting rules and MUST include:
  - **Compact Job ID (`J-xxxxxx`)** alongside `task_id` (tracked in `.shared/job_index.json`).
  - **3-Part Outcome Sections:** concise `✅ Done`, `🎯 Expect`, and `🚫 Do NOT Expect` bullets.
  - **Crisp App-Change Changelog (`📦 App Changes`):** Whenever a job modifies any Android app repo (`madhumangal`, `madhu-qr`, `madhu-assistant`, `madhu-stt`, `madhu-toggles`, `madhu-db-viewer`), MUST include the crisp `format_app_changelog_html` block (`<b>📦 App Changes</b>` with `• <b>App Name</b> (version): summary • <b>/dev/repo</b>`), omitting untouched apps.
  - **Pre-Quota Batch Burn Delta (strictly above remaining quota):**
    - Normal: `📉 Batch used: 5h -26% • Wk -6%` above `📊 Quota left: 5h 74% (4h 40m) • Wk 62% (5d 16h)`.
    - Reset-safe: if a window reset mid-batch (`after > before`), render `5h reset (now 74%)` / `Wk reset (now 100%)` instead of a negative delta; if no baseline exists, render `N/A`.

## 2. Standing B1 Policy (Always-Push Feature Branch + Fail-Closed Secret Gate)
- **Zero local-only changes:** Always commit and push completed work to a feature branch (`feat/*` or `fix/*`, or `wip/<job_id>` on failure). Do not leave finished task changes uncommitted or unpushed.
- **Fail-closed secret pre-push gate:** Before every push, run `validate_push_safety(repo_dir)` (blocks `.p12`, `.key`, `.pem`, `.jks`, `.keystore`, `notify.env`, `.shared/`, and any file `>5MB`; fails closed on git errors).
- **Bridge Hot-Swap Safety:** Never overwrite live `I:\My Drive\Madhumangal_Agent_Bridge\ag_drive_bridge_latest.py` unverified from a task run; stage verified bridge candidates in `.shared/` for owner/mediator approval.

## 3. Persistent Telegram Formatting Rules
- Config stack (lowest -> highest precedence):
  1. `tools/tg_agy_relay/telegram_rules.json` (canonical defaults)
  2. `C:\Users\saura\.madhu_master\tg_relay_rules.json` (host override)
  3. `.shared/tg_relay_rules.json` (workspace override)
- Enforced invariants:
  - `omit_redundant_timestamps: true` (strip top/bottom timestamps and runner UTC timestamps; Telegram renders message timestamps natively. Reply-quote context sent *into* AGY retains original IST timestamp).
  - `max_chars: 3600` hard cap with balanced Telegram HTML tag preservation.
  - Convert Markdown tables, `#` headings, `**bold**`, and fenced code blocks into valid Telegram HTML (`<b>`, `<i>`, `<code>`, `<pre>`, `<blockquote expandable>`).
  - Strip ANSI codes and CI/Gradle noise lines (`trim_low_value_patterns`).

## 4. Tiered Effort Ladder
- **`xhigh`**: Initial greenfield architecture, multi-package setups, or foundational security/bridge design (never silently downgrade).
- **`high`**: Post-setup integration, cross-module Android features, or migrations.
- **`medium` / `low`**: Scoped bugfixes, formatting updates, docs, or single-module tweaks.
- Deterministic checks/scripts/API queries run at **`0%` LLM quota** (`DryRunExecutor`, `LocalScriptExecutor`, Python tools).

## 5. `safe-fs-mcp` Guardrail Policy
- Enforce active mode via `/guard [status|ro|safe_write|code_repo]` (`tools/safe_fs_mcp/`):
  - **`safe_write`** (default for Desktop / Personal): `safe_list`, `safe_read`, `safe_stat`, `safe_policy_status`, `safe_write_new` (create-only `O_EXCL`, never overwrites), `safe_archive` (moves to `_old/`).
  - **`code_repo`**: Explicitly allowlisted Git repositories only (still archive-only, zero delete tool).
  - **`ro`**: Read-only inspection tools only.
- **Zero delete tool exists anywhere in `safe-fs-mcp`**, and immutable denylist paths (`.madhu_keystores`, `notify.env`, `*.p12`, `*.key`, `*.pem`, `.ssh`, `Windows`, `System32`, `AppData`) are always blocked.

## 6. Cross-Repo & Companion Plugin-Boundary Guardrail (`BLOCKED_EXTERNAL_REPO`)
- **`BLOCKED_EXTERNAL_REPO`:** NEVER bypass, demote, or duplicate independent companion apps (`madhu-qr`, `madhu-assistant`, `madhu-stt`, `madhu-toggles`, `madhu-db-viewer`) inside `madhumangal` to manufacture a green run.
- If a bug, crash, or logcat belongs to another repo, **HALT immediately with `BLOCKED_EXTERNAL_REPO`** and report the exact target repo over Telegram (and Stage 1 CEO Ask-Compiler flags repo mismatches in `OPEN_DOUBTS` before execution).
