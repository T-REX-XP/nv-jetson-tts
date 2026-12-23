# Tasks

## 1. Sentence-aware splitter

- [x] 1.1 Implement the rule-based Ukrainian sentence tokenizer + sentence-packing splitter in bot/src/studio.rs (replacing `split()`), with cap, merge threshold (120) and overage (200) as constants.
- [x] 1.2 Dialogue-line cohesion: lines starting with «—» stay whole unless over the hard cap.
- [x] 1.3 Rust tests: sentence preserved whole, hard-cap forced split flagged, tail fragment merged, dialogue+tag cohesion, cap+overage never exceeded, tricky punctuation corpus (ellipsis, quotes, abbreviations).

## 2. Tag metadata instead of voiced tag clips

- [x] 2.1 plan_book: tag spans emit method "tag"; spoken pieces carry their tag text.
- [x] 2.2 Schema: additive `tag_text` column migration on studio_segments.
- [x] 2.3 save_plan: insert only spoken/narration pieces as segments; store tag_text on the spoken row; persist each original clip's text (e.g. `source_text` column) so re-runs read the original, not split pieces; verification reconstructs source text from pieces + tags.
- [x] 2.4 Python + Rust tests: tag not saved as segment, verification passes with tags, text-alteration still rejected, re-run of a directed dialogue book keeps attribution anchors (regression: re-run collapsed to "Dialogue — review"), existing test_book_direction expectations updated deliberately.

## 3. Studio UI

- [x] 3.1 Clip rows show tag metadata as an annotation; no separate tag rows.

## 4. Verify, deploy, archive

- [x] 4.1 Full check battery (cargo fmt/clippy/test, python unittest, ruff, compileall, JS syntax, doc links).
- [x] 4.2 Deploy bot (Jetson) — no worker image change unless src/books changed (then CI image + CM5 rollout); verify on a throwaway import that sentences stay whole and tags are not voiced.
- [x] 4.3 Update docs (audiobook-studio + benchmarking evidence note); archive this change.
