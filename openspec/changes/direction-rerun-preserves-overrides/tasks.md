# Tasks

## 1. Override storage and capture

- [x] 1.1 Add `studio_cast_overrides` migration (project_id, speaker, engine, voice, speed, updated_at) with project-scoped queries.
- [x] 1.2 Extend the `cast` endpoint to upsert overrides alongside the existing segment update.
- [x] 1.3 Rust tests: override upsert, per-project isolation.

## 2. Force re-run and override application

- [x] 2.1 Add `force` to `DirectRequest`; relax the `require_undirected` guard only when force or chapter scope is present.
- [x] 2.2 Pass active overrides into the direction input (`input.casting.overrides`); teach `plan_book`/`map_cast` to consume request-scoped pins (env remains fallback).
- [x] 2.3 Re-apply overrides in `save_plan` after validation; flag pins whose engine is offline.
- [x] 2.4 Implement selective invalidation (snapshot old tuples, clear render state only for changed clips).
- [x] 2.5 Rust + Python tests: force accepted/refused, override wins, unknown-speaker ignored, unchanged clips keep audio, text-alteration still rejected.

## 3. Studio UI

- [x] 3.1 "Re-direct" button with provider/model picker and force checkbox on directed books.
- [x] 3.2 Override badges in the cast list; response flags for offline-engine pins.

## 4. Verify, deploy, archive

- [x] 4.1 Full check battery (cargo fmt/clippy/test, python unittest, ruff, compileall, doc links).
- [ ] 4.2 Deploy: rebuild bot on Jetson, CI image + CM5 rollout; verify a re-run on a real book preserves a manual cast edit.
- [ ] 4.3 Update `docs/audiobook-studio.md`; archive this change.
