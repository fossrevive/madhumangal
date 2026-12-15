---
name: critique-loop
description: Concise Tech Lead, PM, End User critique + static checklist before shipping Tier-2 changes.
---
# Critique & Gate Checklist (`critique-loop`)

Evaluate across 3 lenses (record detailed table in `.shared/responses/` for Tier-2 reviews, keep chat summary `<= 3` lines):
1. **Tech Lead:** Pure `:core:plugin-api` boundary, crash/lifecycle safety, exported Room migrations, `<= 400` LOC/file.
2. **Product Manager:** Complete requirements, honest `healthCheck()` failure states, guarded destructive actions.
3. **End User:** Dark OLED/Material You consistency, `>= 44.dp` targets, working out-of-the-box defaults.
4. **Gates:** `python tools/check_static_gates.py` and `python tools/check_fdroid_compliance.py` report zero violations.
