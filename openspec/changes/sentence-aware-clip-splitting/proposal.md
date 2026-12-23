# Proposal

## Why

Imported books are split into clips by a greedy 600-character word wrap with no sentence awareness (bot/src/studio.rs `split()`), so single sentences are torn across clips mid-thought. Every clip is synthesized as an independent utterance, so these breaks force unnatural pauses and intonation resets, fragment the context used for speaker attribution and stress disambiguation, and add audible seams. Separately, direction currently saves speech tags («— запитала Олена.») as standalone Narrator clips that get read aloud.

## What Changes

- **Sentence-aware clip splitting at import**: clips break at sentence boundaries near the character limit instead of arbitrary word boundaries; short trailing fragments merge into the previous clip; dialogue lines keep their speech tag in the same clip. The character limit itself (edge TTS input limits) is preserved as a hard cap.
- **Speech tags become metadata, not audio** (owner decision): a direction plan no longer saves tag pieces as synthesizable Narrator clips; the tag is stored as attribution metadata on the spoken clip, and the original-text verification reconstructs source text from spoken pieces + tag metadata.
- Existing books keep their current clips; re-import (or a re-split action) applies the new segmentation.

## Capabilities

### New Capabilities

- `clip-segmentation`: how book text becomes Studio clips at import — limits, sentence boundaries, fragment merging, dialogue+tag cohesion.

### Modified Capabilities

- `book-direction`: adds a requirement that speech tags are stored as metadata and never synthesized, with the adjusted text-verification rule.

## Impact

- `bot/src/studio.rs` (`split()`, `add_book_in_tx`) + Rust tests.
- `bot/studio_import.py` unchanged (chapter text only).
- `src/books/book_direction.py` (piece/tag emission), `bot/src/studio/production.rs` (`save_plan` verification + tag metadata storage), segment schema (tag metadata column).
- Render queue must skip non-synthesizable tag metadata; Studio UI shows tags as annotations, not clips.
- Existing directed books are unaffected until re-directed.
