# `tools/tg_agy_relay/` — Manager-Owned Telegram Answering Bot Flow

Pure-Python 3 stdlib package powering unified `/agy` buffered intake, persistent Job ID tracking, reset-safe pre-quota batch burn deltas, DRY per-command help, pluggable LLM-free executors, and anti-bloat Telegram HTML formatting.

## Architecture Data Flow

```text
Owner (Telegram)
  │  /agy ready [project] [effort]
  │  messages + replies (w/ IST ts) + files/photos/voice
  │  [/agy set] -> /agy go [effort]
  ▼
ag_drive_bridge (Single getUpdates Poller)
  │
  ▼
tg_agy_relay.manager.RelayManager  ──► Guardrails: chat_id, sandbox, size/item caps,
  │                                     double-submit lock, RAM check, /guard mode
  ├──► BufferStore (IDLE -> BUFFERING -> STAGED -> COMPILING -> AWAITING_CONFIRM -> RUNNING)
  │      <project>/.shared/tg_agy_stage/<session_id>/
  │        ├── manifest.json
  │        ├── prompt.md (ordered msgs + reply-quote IST ts + B1 push contract)
  │        └── attachments/* (sanitized + sha256)
  ├──► ask_compiler.py (Stage 1 deterministic repo-mismatch & CEO Ask Syntax, 0% LLM quota)
  ├──► JobRegistry (.shared/job_index.json + Drive inbox fallback)
  │      QUEUED -> RUNNING -> PASS / FAILED / KILLED (J-xxxxxx)
  └──► usage_delta (.shared/usage_history.jsonl)
         pre-batch baseline -> reset-safe delta above remaining quota
  ▼
RelayExecutor (Pluggable)
  ├── OutboxAgyExecutor   -> Drive bridge outbox/*.json (AGY cloud/local)
  ├── DryRunExecutor      -> Deterministic validation receipt (0% LLM quota)
  └── LocalScriptExecutor -> Deterministic local script/callable (0% LLM quota)
  ▼
formatter.py + telegram_rules.json -> ONE compact 3-part HTML card (<= 3600 chars)
```

## Unified `/agy` Command Reference

| Command | Behavior |
|---|---|
| `/agy ready [project] [effort]` | Opens persistent buffer (`madhumangal` + `medium` defaults). Supports `xhigh` / `extra-high`. |
| `/agy set` | Validates non-empty buffer and stages `manifest.json`, `prompt.md`, and `attachments/`. |
| `/agy go [--fast] [effort]` | Stages & compiles CEO ask (`AWAITING_CONFIRM`), or submits immediately with `--fast` / `direct` mode. |
| `/agy confirm [job_id]` | Approves an `AWAITING_CONFIRM` CEO ask and submits it to the executor. |
| `/agy answer <text>` | Appends CEO clarification to a pending ask and re-compiles cleanly. |
| `/agy mode [ceo\|direct]` | Views or toggles default confirmation mode (`ceo` by default). |
| `/agy status` | Shows buffer state, active jobs, item/file count, active `/guard` mode, executor, and free RAM. |
| `/agy cancel` | Moves any staged dir to `_cancelled/` (never deletes) and resets state to `IDLE`. |
| `/agy job <id>` | Looks up `J-xxxxxx` or `task_id` in `.shared/job_index.json`, falling back to Drive `inbox/report_*.md` and `master_report_*.md`. |
| `/agy jobs [n]` | Lists last `N` jobs (`1..20`, default `8`) with Job ID, status icon, project, effort, and duration. |
| `/agy help [subcmd]` | Shows unified `/agy` help or detailed help for one subcommand. |
| `/guard [status\|ro\|safe_write\|code_repo]` | Views or updates persistent `safe-fs-mcp` policy mode. |

Legacy top-level aliases (`/agyready`, `/agyset`, `/agygo`, `/agycancel`, `/agystatus`) remain supported silently in the router without bloating Telegram's `setMyCommands` menu.

## DRY Per-Command Help (`help_renderer.py`)

Single-source `COMMAND_REGISTRY` metadata (`usage`, `example`, `category`, `subcommands`) powers:
- `/help` (compact categorized index)
- `/help <cmd>` (e.g., `/help guard`, `/help workers`, `/help agy`)
- `/<cmd> help`, `/<cmd> -h`, `/<cmd> --help` (including subcommands like `/agy job help`)

## Pre-Quota Batch Burn Delta (`usage_delta.py`)

- Deduplicates parsed `latest_agy_usage.json` snapshots by `ts_ist` into `.shared/usage_history.jsonl` (bounded to 500 entries).
- Captures a pre-batch baseline and renders the delta strictly above remaining quota:
  - Normal: `📉 Batch used: 5h -26% • Wk -6%` above `📊 Quota left: 5h 74% (4h 40m) • Wk 62% (5d 16h)`
  - Mid-batch reset (`after > before`): `5h reset (now 74%)` / `Wk reset (now 100%)` (or `N/A` if no baseline).

## Standing B1 Always-Push & 3-Part Outcome Contract

- Completed work MUST be committed and pushed to a feature branch (`feat/*`, `fix/*`, or `wip/<job_id>` on failure) behind `validate_push_safety()` (fail-closed gate blocking `.p12`, `.key`, `.pem`, `notify.env`, `.shared/`, and files `>5MB`).
- Every completion/failure card includes `Job: J-xxxxxx` and concise `✅ Done`, `🎯 Expect`, and `🚫 Do NOT Expect` sections.

## LLM-Free Usage Examples

```python
from pathlib import Path
from tools.tg_agy_relay import DryRunExecutor, RelayManager

mgr = RelayManager(default_repo=Path("."), executor=DryRunExecutor())
mgr.handle_message({"chat": {"id": "1"}, "message_id": 10, "text": "/agy ready madhumangal xhigh"})
mgr.handle_message({"chat": {"id": "1"}, "message_id": 11, "text": "Run deterministic check"})
resp = mgr.handle_message({"chat": {"id": "1"}, "message_id": 12, "text": "/agy go"})
print(resp.data["job_id"], resp.html_text)
```
