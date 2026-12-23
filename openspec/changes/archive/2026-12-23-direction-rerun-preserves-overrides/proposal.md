# Proposal

## Why

Once a book is directed, the Direct book button refuses to re-run ("This book is directed…"), and `save_plan` deletes and re-inserts draft segments — so a re-run would wipe manual cast edits anyway. Users cannot re-trigger extraction after fixing text, switching provider/model, or improving the cast, which is the exact workflow the owner asked for ("user must be able to call direct book button, and this must retrigger process of extraction again").

## What Changes

- The Direct book action accepts a **force re-run** on an already-directed book (whole book or selected chapters) with an explicit provider/model choice.
- **Manual cast overrides survive re-runs**: per-speaker engine/voice edits made in the Studio are stored separately and re-applied after each new plan (override wins over automatic mapping).
- **Stale-render invalidation**: clips whose speaker or voice changed get their rendered audio invalidated; unchanged clips keep their audio.
- Original-text and clip-order verification on save is preserved unchanged.

## Capabilities

### New Capabilities

- `book-direction`: book direction run lifecycle — running, re-running, override preservation, and render invalidation semantics.

### Modified Capabilities

None (no existing specs yet; this change introduces the capability).

## Impact

- `bot/src/studio/production.rs` (`read_source` guard, `direct` handler, `save_plan`, `cast` endpoint).
- New DB table for cast overrides; Studio web console Direct button.
- `src/books/book_direction.py` / `voice_registry.py` consume overrides (already supported via `TTS_CAST_OVERRIDES`; now also request-scoped).
- Render queue invalidation logic.
