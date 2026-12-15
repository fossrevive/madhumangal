# `tools/tg_agy_relay/` — Manager-Owned Telegram Answering Bot Flow

Pure-Python 3 stdlib package powering buffered Telegram-to-AGY intake, reply-quote context extraction, attachment staging, pluggable LLM-free executors, and anti-bloat Telegram HTML formatting.

## Architecture Data Flow

```text
Owner (Telegram)
  │  /agyready [project] [effort]
  │  messages + replies (w/ IST ts) + files/photos/voice
  │  [/agyset] -> /agygo [effort]
  ▼
ag_drive_bridge.py (Single getUpdates Poller)
  │
  ▼
tg_agy_relay.manager.RelayManager  ──► Guardrails: chat_id, sandbox, size/item caps,
  │                                     double-submit lock, RAM check, /guard mode
  ▼
BufferStore (IDLE -> BUFFERING -> STAGED -> SUBMITTED)
  │  stages <project>/.shared/tg_agy_stage/<session_id>/
  │    ├── manifest.json
  │    ├── prompt.md (ordered msgs + reply-quote IST ts + attachments)
  │    └── attachments/* (sanitized + sha256)
  ▼
RelayExecutor (Pluggable)
  ├── OutboxAgyExecutor   -> Drive bridge outbox/*.json (AGY cloud/local)
  ├── DryRunExecutor      -> Deterministic validation receipt (0% LLM quota)
  └── LocalScriptExecutor -> Deterministic local script/callable (0% LLM quota)
  │
  ▼
formatter.py + telegram_rules.json -> ONE compact Telegram HTML card (<= 3600 chars)
```

## Command Reference

| Command | Behavior |
|---|---|
| `/agyready [project] [effort]` | Opens persistent buffer (`madhumangal` + `medium` defaults). Supports `xhigh` / `extra-high`. |
| `/agyset` | Validates non-empty buffer and stages `manifest.json`, `prompt.md`, and `attachments/`. |
| `/agygo [effort]` | Auto-runs `/agyset` if still `BUFFERING`, attaches active `/guard` mode, submits to executor. |
| `/agycancel` | Moves any staged dir to `_cancelled/` (never deletes) and resets state to `IDLE`. |
| `/agystatus` | Shows buffer state, item/file count, active `/guard` mode, executor, and free RAM. |
| `/guard [status\|ro\|safe_write\|code_repo]` | Views or updates persistent `safe-fs-mcp` policy mode. |

## Reply-Quote & Timestamp Rules

- **Inbound to AGY:** When you reply to any Telegram message, `extract_reply_context()` captures the replied text/caption, sender/bot label, `message_id`, and **original Telegram timestamp converted to IST (`+05:30`)**, bundling it into `prompt.md` and `manifest.json`.
- **Outbound to Owner:** Because Telegram already displays message timestamps natively, `formatter.py` strips redundant top/bottom/runner timestamps per `omit_redundant_timestamps: true`, trims CI/Gradle noise, converts Markdown tables/headings/code blocks into valid balanced Telegram HTML, and wraps long secondary details in `<blockquote expandable>`.

## Persistent Rules Customization

Override precedence (lowest -> highest):
1. `tools/tg_agy_relay/telegram_rules.json` (defaults)
2. `C:\Users\saura\.madhu_master\tg_relay_rules.json` (host-wide override)
3. `<repo>/.shared/tg_relay_rules.json` (workspace override)

## LLM-Free Usage Examples

```python
from pathlib import Path
from tools.tg_agy_relay import DryRunExecutor, LocalScriptExecutor, RelayManager

mgr = RelayManager(
    default_repo=Path("."),
    executor=DryRunExecutor(),
)
mgr.handle_message({"chat": {"id": "1"}, "message_id": 10, "text": "/agyready madhumangal xhigh"})
mgr.handle_message({"chat": {"id": "1"}, "message_id": 11, "text": "Run deterministic check"})
resp = mgr.handle_message({"chat": {"id": "1"}, "message_id": 12, "text": "/agygo"})
print(resp.html_text)
```

## Troubleshooting

- **`409 Conflict` from Telegram:** Ensure only ONE instance of `tools/ag_drive_bridge.py` is running; never launch a second `getUpdates` poller on `AG_TG_BOT_TOKEN`.
- **`Attachment rejected`:** Default caps are `20 MB` per file and `50 MB` per staged bundle (`telegram_rules.json`).
- **Low RAM warning (`< 4.0 GB`):** Stop Colibri/local LLMs before running Gradle or AGY tasks.
