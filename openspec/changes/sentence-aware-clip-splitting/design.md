# Design

## Context

- Import splitting: `split()` in bot/src/studio.rs greedily wraps words at `min(max_chars, 600)` with no sentence awareness; called from `add_book_in_tx`. The 600 cap exists for edge TTS input limits and stays.
- Direction pieces: `plan_book`/`split_dialogue` (src/books/book_direction.py) emit spoken pieces and tag pieces; `save_plan` (bot/src/studio/production.rs) saves every piece as a segment, so tags become Narrator clips that get synthesized. Verification requires joined piece text == source text.
- Owner decision (2026-12-23): speech tags are metadata only, never read aloud.
- Segment ids are regenerated on re-runs; anything referencing clips must use (chapter_id, ordinal) or source ids.

## Goals / Non-Goals

**Goals:**
- Sentence-boundary-aware import splitting within the existing char cap.
- Short-tail fragment merging with a bounded overage.
- Dialogue+tag cohesion at import.
- Tags stored as metadata, never synthesized; verification reconstructs source text.
- **Re-run source regression (found during `cast-extraction-mistral` on-device
  verification, A/B-confirmed, independent of that change)**: `read_source`
  builds direction input from `studio_segments`; after any direction run the
  clips are split into speech/tag pieces (`— Вітаю, друзі` + `— сказав
  Михайло.`), so a force re-run loses its attribution anchors and every group
  collapses to `Dialogue — review`. Fix here: persist each original clip's
  text (additive column, e.g. `studio_segments.source_text` on the first piece
  row or an equivalent per-chapter store) and make `read_source` prefer it
  over the joined piece text.

**Non-Goals:**
- No re-splitting of existing projects automatically (re-import or explicit re-split action later).
- No NLP-grade sentence tokenization dependency — a deterministic rule-based splitter for Ukrainian punctuation (. ! ? … plus closing »"“ and dash) is sufficient and testable.
- No change to TTS engine input handling beyond the cap.

## Decisions

- **Splitter**: rule-based sentence tokenizer over Ukrainian punctuation; greedy packing of whole sentences up to the cap; a sentence longer than the cap splits at the nearest clause boundary (comma/semicolon/dash) within the cap, else word boundary, flagged `split_forced` for review.
- **Merge**: trailing fragment < 120 chars merges into the previous clip if combined length ≤ cap + 200 overage; constants configurable via cfg with these defaults.
- **Dialogue cohesion**: source lines starting with «—» keep the whole line (dialogue + tag) together; the splitter never breaks inside a dialogue line unless it exceeds the hard cap.
- **Tag metadata**: new nullable column `studio_segments.tag_text` (plus keep `direction_method`); plan pieces with method "tag" (new method value) are not inserted as segments — instead the spoken piece's row carries tag_text. save_plan verification reconstructs each source clip as spoken pieces + their tags in order and compares compact-normalized text as today.
- **Render queue**: unchanged — tag metadata never becomes a segment row, so nothing to skip.
- **Studio UI**: clip rows show the tag as a small annotation (e.g. «tag: запитала Олена») under the text; no separate row.
- **plan_book change**: tag spans get method "tag" instead of "narration"; spoken pieces unchanged; Narrator narration pieces unchanged.

## Risks / Trade-offs

- Verification reconstruction must exactly reproduce source text (compact-normalized) — covered by existing and new tests; a mismatch fails the save loudly as today.
- Sentence tokenization edge cases (abbreviations, ellipses, quotes) — rule-based splitter with a test corpus of tricky Ukrainian punctuation; forced-split flag surfaces leftovers for review.
- Existing directed books keep old clips until re-directed; mixed old/new segmentation within a book is possible after chapter-scoped re-direction — acceptable, documented.
- Tag metadata column adds schema migration; older bot binaries ignore the column (additive).
