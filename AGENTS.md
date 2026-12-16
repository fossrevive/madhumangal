# AGENTS.md — Madhumangal v2.0

Modular, plug-and-play Android personal memory & proactive autopilot (`INTERRUPT`, `REPLY`, `RECORD` + `Personalised Mode`).

## Task Tiering & Quota Discipline (LOCKED)
- **Tier 0/1 (Easy/Scoped: `<= 3` files, scripts, docs, tests, single-module fix):** Follow `.agents/skills/fast-lane/SKILL.md`. **1 direct agent, ZERO subagents**, scoped `--tests` + `python tools/check_static_gates.py`. Skip `plans/`, `postmortems/`, and full APK rebuilds.
- **Tier 2 (Multi-module, Room migration, or release):** Execute `.agents/skills/dev-loop/SKILL.md` + `critique-loop`.
- **Sequential Default:** Run **1 direct agent**; spawn subagents (max 3) ONLY for explicit cross-module parallel builds.

## Response & Branch-Sync Contract (LOCKED)
- **Lean Chat:** Keep `agy` chat replies short (`<= 8` lines: `STATE:` + crisp verdict/delta + file links + `P: Gate`). Zero pasted code/diffs; skip tables unless requested.
- **Response Offload:** Write heavy Breadcrumb/Approval tables, multi-expert audits, or handoffs to `.shared/responses/<YYYYMMDD_HHMMSS>_<slug>.md` (keep newest `30`) and update `.shared/responses/LATEST_SYNC.md`.
- **New Branch / Thread Sync:** Load `.agents/skills/branch-sync/SKILL.md` (`LATEST_SYNC.md` / `python tools/sync_brief.py`) instead of re-explaining project history.
- **Mediator, Telegram & FS Guardrails:** See [docs/MEDIATOR_SYNC_AND_FLOWS.md](docs/MEDIATOR_SYNC_AND_FLOWS.md), `.agents/skills/telegram-ops-notify/SKILL.md`, and `tools/safe_fs_mcp/README.md`.

## Environment & Test Rules
- Always set `ANDROID_HOME` (`%LOCALAPPDATA%\Android\Sdk` on Windows) and pass `-q --no-daemon` to Gradle.
- **Robolectric:** Never call `Robolectric.buildActivity(MainActivity).setup()` on animated/live Compose screens; use `@Test(timeout = 30_000)`.

## Module Ownership Lock (Parallel Runs)
- `architect`: `:core:plugin-api`, `:core:kernel`, `:core:security`, `gradle/`, `settings.gradle.kts`, `plans/`
- `audio-voice`: `:core:audio`, `:plugins:stt-*`, `:plugins:voice-interrupter`
- `memory-automation`: `:core:database`, `:plugins:llm-*`, `:plugins:action-*`, `:plugins:trigger-*`, `:plugins:personalization`
- `ui-compose`: `:app/src/main/java/com/madhumangal/ui/**`
- `qa-verifier`: `**/src/test/**`, `.github/workflows/**`, static gates

## Branching, Safety & Versioning
- NEVER delete any file (`rm`/`del`/`Remove-Item`/`unlink`/Recycle Bin) or touch unrelated old files; if removing from an active path, create a local archive folder (e.g. `.shared/_archive/<YYYYMMDD>/`) and move it there.
- Work only on `feature/*`, `bug/*`, `hotfix/*`, or `chore/*`; never commit directly to `main`. Commit/push only after gates pass (`qa-verifier` green for `origin`).
- **Cross-Repo Boundary (`BLOCKED_EXTERNAL_REPO`):** NEVER bypass, demote, or duplicate independent companion apps (`madhu-qr`, `madhu-assistant`, `madhu-stt`, `madhu-toggles`, `madhu-db-viewer`) inside `madhumangal` to manufacture a green run. If a bug or logcat belongs to another repo, HALT immediately with `BLOCKED_EXTERNAL_REPO` and report the exact target repo to Telegram.
- No hardcoded legacy brand strings (`GoodBot`, `GoodEcho`, `Echo AI`, `com.echo`) or unredacted secrets.
- Keep `version.properties` on `0.x.y` (`VERSION_CODE < 10000`) until explicit F-Droid `1.0.0` release; align `fastlane/metadata/android/en-US/changelogs/<VERSION_CODE>.txt` (`<= 500` chars).
