# Tasks

## 1. Splitter fix

- [x] 1.1 `chapters()` (bot/src/books.rs): `heading` and `subheading` both start a new chapter; heading text never enters chapter text; digit-only titles keep `Розділ N` for both kinds; empty chapters dropped.
- [x] 1.2 Update `public_book_urls_and_chapter_boundaries` to the new expectations; add tests: subheading starts a chapter, heading text absent from every chapter text, consecutive headings drop the empty chapter, front matter keeps `Початок`.

## 2. Wrap-up

- [x] 2.1 Battery (cargo fmt --check / clippy -D warnings / cargo test --locked, doc links) + commit + push.
- [ ] 2.2 Deploy Jetson bot rebuild; re-import "Хороша сестра" (delete project + Create audiobook) and verify ~32 chapters with no heading clips; archive the change.

Deploy note 2026-12-24: fix live on Jetson at 3b1af3a. Re-import of Хороша сестра still pending the user's decision (deletes the project's 12 rendered clips); keeping this change open until then.
