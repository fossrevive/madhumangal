---
trigger: always_on
---
# Modular Plugin Architecture

1. **Dependency Inversion:** `:core:kernel` depends ONLY on pure Kotlin contracts in `:core:plugin-api`.
2. **Plugin Isolation & DI:** Domain capabilities live in isolated `:plugins:*` modules and self-register via Hilt `@IntoSet` / `@IntoMap`.
3. **Zero-Edit Swappability:** Adding/disabling a plugin must never require editing `:core:kernel` or peer plugins.
4. **Runtime Health Contract:** Every plugin exposes `healthCheck()` before UI or schedulers invoke it.
5. **Cross-Module Order:** Propose shared contract changes in `plans/` and land in `:core:plugin-api` first.
