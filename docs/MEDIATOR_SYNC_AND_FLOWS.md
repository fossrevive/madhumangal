# Mediator Sync & Autonomous Flows (Madhumangal Ecosystem)

This document defines the canonical architecture, daemon topology, quota-saving rules, Telegram answering bot flow, and custom guardrailed filesystem MCP workflow so Antigravity (`agy`) and host automation scripts operate safely and directly with the owner.

## 1. Host & Drive Bridge Topology

- **Workspace Root (Sandboxed):** `C:\Users\saura\Documents\Projects\transcribe` (plus explicitly registered sibling projects under `C:\Users\saura\Documents\Projects`).
- **Drive Exchange Root:** `I:\My Drive\Madhumangal_Agent_Bridge` (`outbox/`, `inbox/`, `master_ops/`, `queries/`, `processed/`).
- **Local Daemons:**
  1. `madhu_master_manager.py` (`C:\Users\saura\.madhu_master\`) — `0%` LLM quota executor polling `master_ops/*.op.json` (`600s` cap per step, reports in `inbox/master_report_*.md`).
  2. `ag_drive_bridge.py` (`tools/ag_drive_bridge.py`, `v7.9.2+`) — polls `outbox/`, executes `agy` or local Colibri tasks, serves optional LAN pairing HTTP/UDP, runs `queries/` listener, and runs the **single** `getUpdates` Telegram poller on `AG_TG_BOT_TOKEN` (from `.shared/notify.env`).
  3. `live_heartbeat_daemon.py` — writes `inbox/live_heartbeat.json` (free RAM, daemon liveness, queue depths, repo git status).
  4. `agy_usage_sidecar.py` + `fetch_agy_usage.py` — writes `inbox/latest_agy_usage.json` with `usage_notify_mode="silent"` and `usage_idle_polling_enabled=false`.
  5. `ci_autofix_daemon` — monitors GitHub Actions CI (`fossrevive/madhumangal`).

> [!IMPORTANT]
> **Single-Poller Invariant:** `tools/ag_drive_bridge.py` owns the sole Telegram `getUpdates` long-polling loop on `AG_TG_BOT_TOKEN`. Never start a second `getUpdates` poller on the same bot token (`409 Conflict`).

## 2. Quota-Saving & Effort Policy

1. **Deterministic Tasks = `0%` LLM Quota:** GitHub API polling, release checks, static gates, file archiving, and deterministic scripts run via reusable Python scripts (`DryRunExecutor`, `LocalScriptExecutor`, `tools/ci_watch_and_notify.py`, `tools/sync_brief.py`), not LLM turns.
2. **Thread & Branch Sync (`branch-sync`):** Read `.shared/responses/LATEST_SYNC.md` first; refresh via `.venv\Scripts\python.exe tools/sync_brief.py`.
3. **Fast-Lane (`fast-lane`):** Use 1 direct agent (`0` subagents) for `<= 3`-file edits; run scoped tests and `tools/check_static_gates.py`.
4. **RAM Safety Guardrail:** Keep `colibri` stopped during cloud `agy`, Gradle, or Docker builds (`min_free_ram >= 4.0 GB`).
5. **Tiered Effort Ladder:**
   - Initial greenfield architecture / complex multi-package setup: **`xhigh`** (never silently downgraded to `medium`).
   - Post-setup integration & major cross-module features: **`high`**.
   - Formatting, docs, and targeted tweaks: **`medium`** or **`low`**.

## 3. Telegram Answering Bot Flow (`tools/tg_agy_relay/`)

The bridge Telegram listener delegates relay intake, staging, guardrails, and outcome formatting to the standalone stdlib package `tools/tg_agy_relay/`:

- **State Machine (Atomic Per-Chat JSON):** `IDLE -> BUFFERING -> STAGED -> SUBMITTED`
- **Commands:**
  - `/agyready [project] [effort]`: Opens a persistent intake buffer for the chat. All subsequent text, captions, documents, photos, audio, voice, video, and reply-quotes append in order **without** triggering AGY early.
  - `/agyset`: Validates non-empty buffer, enforces file/bundle caps and path-traversal guards, extracts `reply_to_message` quote + sender + original **IST** timestamp, and stages `<project>/.shared/tg_agy_stage/<session_id>/` (`manifest.json`, `prompt.md`, `attachments/*`).
  - `/agygo [effort]`: Acquires double-submit lock, automatically runs `/agyset` if state is `BUFFERING` (single DRY staging path), attaches active `/guard` mode + persistent Telegram formatting rules, checks free RAM, and submits to the active `RelayExecutor` (`OutboxAgyExecutor`, `DryRunExecutor`, or `LocalScriptExecutor`).
  - `/agycancel` & `/agystatus`: Safely moves any staged artifacts to `_cancelled/` (never deletes) and reports current buffer/guard/RAM status.
  - `/guard [status|ro|safe_write|code_repo]`: Inspects or switches the persistent `safe-fs-mcp` policy mode.
- **Persistent Formatting Rules (`tools/tg_agy_relay/telegram_rules.json`):**
  - Overrides supported at `C:\Users\saura\.madhu_master\tg_relay_rules.json` and `<repo>/.shared/tg_relay_rules.json`.
  - Strips redundant body timestamps (Telegram natively renders timestamps) and CI/runner noise.
  - Converts Markdown tables, headings, bold/italic, links, and fenced code blocks into balanced Telegram HTML (`<= 3600` chars) with `<blockquote expandable>` for secondary details.
  - **Mandatory Outcome Notification:** Every task success or failure (including `telegram_relay` tasks referencing the originating `/agygo` `message_id`) is formatted into one compact Telegram card and delivered to the owner.

## 4. Custom Guardrailed Filesystem MCP (`tools/safe_fs_mcp/`)

To prevent unintended file edits or deletions across personal folders (`Desktop`, `Documents`, `Downloads`) even under `--dangerously-skip-permissions`:

- **Pure Primitives (`ops.py`) + Stdlib JSON-RPC `stdio` Server (`server.py`):** Exposes strictly `safe_list`, `safe_read`, `safe_stat`, `safe_policy_status`, and (when mode permits) `safe_write_new` (create-only `O_CREAT | O_EXCL`) and `safe_archive` (moves to `_old/<YYYYMMDD_HHMMSS>_<name>`). **Zero delete/unlink tool exists.**
- **Modes (`guard_policy.json` + `.shared/safe_fs_guard_policy.json`):**
  - `ro`: Read-only (`safe_list`, `safe_read`, `safe_stat`, `safe_policy_status`).
  - `safe_write` (default for Desktop/Personal): adds create-only `safe_write_new` and archive-only `safe_archive`.
  - `code_repo`: explicitly allowlisted Git repositories only (still archive-only, zero delete tool).
- **Immutable Denylist:** `.madhu_keystores`, `notify.env`, `*.p12`, `*.key`, `*.pem`, `.ssh`, `Windows`, `System32`, `AppData`, plus `realpath` symlink-escape checks.
- **OS Layer (`setup_windows_sandbox.ps1`):** Dry-run by default (`-Apply` required for actual changes); pairs low-privilege Windows account `agy_runner` and NTFS `Deny` ACLs with the shell-less MCP boundary.

## 5. External Release & Signing Channels

- **GitHub REST API:** Token resolved via `tools/ci_watch_and_notify.py:get_github_token()`.
- **Signing & F-Droid:** Keystores stay exclusively outside the repo in `C:\Users\saura\.madhu_keystores\`; official `/repo` serves Beta/General only and `/dev/repo` serves Dev/Alpha only (zero debuggable APKs).
- **Telegram Release Broadcasts:** Handled by `.github/workflows/post-telegram-guide.yml` (`topic_id=3`, `pin_message=true`, `silent=true`).
