# Tasks

## 1. Coordinator

- [x] 1.1 Settings key `engine_tuning` + GET/PUT extension of `/api/studio/engines/config` (validation: known engine, known key, type-checked value; 400 otherwise; unparsable stored value reads as empty). Tests: round-trip persist, unknown engine/key rejected, junk stored value reads empty.
- [x] 1.2 Capabilities map in `bot/src/cluster.rs`; `EngineView` gains the `tuning` spec; `/api/state` carries it. Tests: map contents for liltts engines, empty for untunable engines.
- [x] 1.3 `worker.rs` render request merges `"tuning"` from settings for `job.prefs.engine`; `remote.rs` forwards it in the node request. Tests: bridge request carries tuning; stub node asserts receipt; engine without settings sends no tuning key.

## 2. Workers

- [x] 2.1 `bot/tts_worker.py`: lilTTS frontend built per distinct tuning config (cache keyed by the normalized config); keys `neural_stress` / `dictionary_stress` / `verbalizer` / `part_pause_ms`; unset keys preserve current env-derived behavior; diagnostics on stderr only.
- [x] 2.2 `src/cluster/cluster_agent.py` passes `tuning` through to `cm5_worker.py`; `cm5_worker.py` applies the keys its engines support and ignores unknown keys.
- [x] 2.3 Python tests for both workers (config cache behavior, key application, unknown-key tolerance).

## 3. UI

- [x] 3.1 Engines page per-row Tuning panel rendered from the `EngineView.tuning` spec; save via PUT; success re-fetches config; failure notifies inline; busy handling re-renders after busy reset (no locked buttons).
- [x] 3.2 `node --check` + both-way id audit + zero inline styles (CSP `style-src 'self'`).

## 4. Wrap-up

- [ ] 4.1 Full battery + deploy (Jetson bot + bridge restart, CM5, 148) + live verify (toggle neural stress off/on for liltts-gpu, render the same clip, confirm the audible difference and the request payload) + archive.
