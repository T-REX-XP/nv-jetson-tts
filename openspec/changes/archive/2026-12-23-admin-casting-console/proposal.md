# Proposal

## Why

Automatic casting shipped with env-file tuning only (`TTS_CAST_OVERRIDES`, `TTS_VOICE_MAP_W_*` on the coordinator, service restart required). The admin center exposes just a read-only `GET /api/studio/voices`. The owner requirement is that the admin can tune the casting process **via the admin center**, not by editing files on a headless node.

## What Changes

- Admin center **Casting** section: browse the voice catalog with metadata (gender, age, timbre, language, tier, backend), edit mapping weights, edit cast overrides per character, pin the narrator voice, and inspect gender-inference evidence (method/confidence/conflict) from the last direction run.
- Saved config takes effect on the **next direction run without a service restart**, on both coordinator-local and worker direction paths.
- This change also **baselines the already-shipped registry mapping behavior** into specs (it was deployed before OpenSpec existed).

## Capabilities

### New Capabilities

- `voice-casting`: voice metadata registry, automatic gender-aware character→voice mapping, and its admin management surface.

### Modified Capabilities

None yet (first spec for this area; the as-built mapping behavior is baselined here).

## Impact

- Bot Rust API: new `GET/PUT /api/studio/casting` endpoints + persistence table; web console UI.
- `src/books/voice_registry.py` / `book_direction.py`: consume request-scoped casting config from the direction input.
- Direction input JSON gains a `casting` object (works for worker path without container env changes).
- Docs: `docs/audiobook-studio.md` casting section rewrite.
