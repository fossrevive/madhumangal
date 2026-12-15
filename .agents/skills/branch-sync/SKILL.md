---
name: branch-sync
description: Quickly sync a new git branch or fresh agent thread to live Madhumangal + FOSSRevive state with minimal token cost.
---
# New Branch / Thread Sync (`branch-sync`)

Run this once at the start of any fresh branch or conversation instead of re-reading logs or asking the user to repeat context:

1. Read `.shared/responses/LATEST_SYNC.md` (if missing or stale, run `python tools/sync_brief.py` first).
2. Read the newest `.shared/responses/<timestamp>_*.md` file ONLY if a specific prior audit/gate table is needed for the current task.
3. Confirm current git branch, dirty state, and active blocker from `LATEST_SYNC.md`, then use `.agents/skills/fast-lane/SKILL.md` for scoped work or `dev-loop` for multi-module phases.
4. For host flows, Telegram notifications, and FS guardrails, see `docs/MEDIATOR_SYNC_AND_FLOWS.md`, `.agents/skills/telegram-ops-notify/SKILL.md`, and `tools/safe_fs_mcp/README.md`.
