---
name: fast-lane
description: Low-token, zero-subagent execution mode for easy/scoped tasks (<=3 files, docs, scripts, targeted bugfixes, or quick lookups).
---
# Fast-Lane Frugal Execution (`fast-lane`)

Use this skill by default for easy/scoped tasks to stop unnecessary subagent and context quota waste:

1. **Zero Subagents:** Do NOT call `invoke_subagent` or `swarm` when direct `read_file`, `edit_file`, or `run_command` can finish in `<= 5` tool calls. Every subagent duplicates the full system prompt, rules, and MCP schemas.
2. **Locate Before Reading:** Search with `Select-String` / `rg -n`, then `read_file` only the relevant `<= 120`-line slice. Never re-read unchanged files.
3. **Skip Heavy Ceremony:** Do NOT create `plans/*.md`, `docs/postmortems/*.md`, full `assembleDebug`, or multi-expert `.shared/responses/` essays for trivial/scoped edits.
4. **Scoped Verification Only:** Run `python tools/check_static_gates.py` plus only the targeted `--tests` or Python `unittest` file you touched.
5. **Thin Output:** Reply in `<= 6` crisp lines unless user explicitly requests a deep file dump.
