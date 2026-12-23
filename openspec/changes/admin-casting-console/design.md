# Design

## Context

- Shipped today: `src/books/voices.catalog.json` (46 voices, 13 engines) read by `voice_registry.py` and embedded in the bot via `include_str!`; `GET /api/studio/voices` returns catalog + env-derived config; tuning requires editing the coordinator env file and restarting the service.
- Direction runs happen in two paths: coordinator-local (`cloud_direction.py` subprocess, inherits bot env) and worker (`book_production.direct_book` on the CM5 container).
- `map_cast` already accepts `overrides` and `weights` arguments; env parsing is the current default source.

## Goals / Non-Goals

**Goals:**
- Admin-center editing of weights, per-character pins, narrator pin; effective next run, no restart, both direction paths.
- Baseline the shipped mapping behavior in specs.
- Validation of saved config against the catalog and live engine inventory.

**Non-Goals:**
- No editing of catalog metadata (gender/tier) in the UI in this change — catalog stays a repo-curated file (UI shows it read-only).
- No per-book cast table yet (that is `cast-extraction-mistral`); overrides here are global/per-speaker names.
- No UI for gender-inference rule tuning (lexicon edits stay repo-curated).

## Decisions

- **Storage**: new table `studio_casting_config(key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at)` holding a single JSON document `{"weights": {...}, "overrides": {...}, "narrator": {...}}`; env vars remain the fallback when the document is absent.
- **Request-scoped delivery**: the bot injects the saved config into the direction input JSON as `input.casting`; `plan_book` passes it to `map_cast` (argument precedence: request > env > built-in defaults). The worker path needs no container env or file sync — the config travels with the request.
- **API**: `GET /api/studio/casting` (config + catalog + live engines + last-run gender evidence summary), `PUT /api/studio/casting` (validate then persist). Validation: weights numeric ≥ 0; pins reference catalog engine/voice pairs; narrator pin `engine:voice` format.
- **UI**: new Studio "Casting" tab — catalog table (read-only metadata), weight inputs, overrides editor (speaker → gender and/or engine:voice), narrator pin field, save button with validation errors, and a gender-evidence list from the last plan's `cast` output (method/confidence/conflict badges).
- **Evidence surface**: plan `cast` entries already carry gender/method/confidence/conflict; the bot persists a compact summary per project for the UI.

## Risks / Trade-offs

- Precedence complexity (request > env > default) — documented in the spec and covered by tests; env remains for headless/break-glass tuning.
- Worker images must understand `input.casting` — deploy bot and image together (CI + rollout task).
- Concurrent edits: last-write-wins on the single JSON document; acceptable for a single-admin console.
