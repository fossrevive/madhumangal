---
name: dev-loop
description: Autonomous Tier-2 workflow for multi-module features, DB migrations, or releases. For <=3 files or single-module tasks, use fast-lane instead.
---
# Tier-2 Development Loop (`dev-loop`)

For small (`<= 3` file, script, doc, or single-module) tasks, stop and use `.agents/skills/fast-lane/SKILL.md` to save quota. Run full steps below only for multi-module work, Room migrations, or releases:

1. **Plan:** Write concise checklist in `plans/phase-<N>-design.md`; lock module paths.
2. **Code:** Implement strictly within `.agents/rules/01_safeguards_and_limits.md` (`<= 400` lines/file, zero stubs/mocks).
3. **Unit Tests:** Add deterministic `*Test.kt` for every new path/migration/synthetic waveform.
4. **Self-Correct:** Run `.\gradlew.bat testNormalDebugUnitTest -q --no-daemon` until 100% green.
5. **Verify:** Run `.agents/skills/android-verify/SKILL.md` (`check_static_gates.py`, `check_fdroid_compliance.py`, `assembleNormalDebug`).
6. **Post-Mortem:** Append `<= 25` lines to `docs/postmortems/YYYY-MM.md` (Root Cause, Fix, Regression Test) on non-trivial phases/incidents.
7. **Critique:** Run `.agents/skills/critique-loop/SKILL.md`.
8. **Branch Commit:** Commit on `feature/*` / `bug/*` / `hotfix/*` / `chore/*`; push only after full green gates.
