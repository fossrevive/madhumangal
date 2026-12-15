---
trigger: always_on
---
# Safeguards & Purity Invariants

1. **File Ceiling:** Keep every `.kt` file `<= 400 lines`. Zero business logic inside Composables.
2. **Zero Fake Data / Stubs:** Never mock STT, LLM, diarization, or network outputs in `src/main`. Return structured failure/unavailable states; forbid `// TODO`, dummy bodies, or `pass` stubs.
3. **Zero Phantom UI:** Render capabilities/plugins only when `healthCheck() == Healthy`.
4. **Banned Constructs:** Zero `runBlocking` in `src/main`, zero `System.gc()`, zero `fallbackToDestructiveMigration`, zero regex JSON parsing (use `JSONObject` / `kotlinx.serialization`).
5. **Dynamic Bot Identity:** Zero hardcoded `"Madhu"`, `"GoodBot"`, `"GoodEcho"`, `"Echo AI"`, or `"com.echo"` literals; resolve identity from user preferences.
6. **Synthetic Audio Tests:** Test decoders, ring writers, and VAD using deterministic synthetic PCM waveforms.
7. **Archive Folder Only (NEVER Delete):** NEVER delete ANY file (`rm`, `del`, `Remove-Item`, `unlink()`, `rmdir /s`, or Recycle Bin deletion), and never prune old user files unrelated to active flow. Whenever an obsolete file must be removed from an active path, create/use a local archive folder (e.g. `.shared/_archive/<YYYYMMDD>/`) and MOVE it there.
