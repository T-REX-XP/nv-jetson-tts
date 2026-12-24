# Proposal: chapter splitting recognizes all heading levels and never reads headings aloud

## Why

Diagnosed on the live book "Хороша сестра" (library book 546, 99 pages): the
crawler tagged 2839 paragraphs, 32 `subheading` blocks (the book's real section
titles — two interleaved diaries, `ЩОДЕННИК РОУЗ ІНҐРІД КАСЕЛ` / `ФЕРН`) and
exactly 1 `heading` (`ПОДЯКИ`). The chapter splitter only breaks on
`kind == "heading"` (books.rs `chapters()`), so the entire book fell into the
default `Початок` chapter (2928 clips) with `ПОДЯКИ` as the only second
chapter. Additionally, detected heading text is pushed into the chapter
paragraphs, so headings are synthesized as narrator clips (all-caps section
titles read aloud by Siren). User decision 2026-12-24: fix both.

## What changes

- `chapters()` in `bot/src/books.rs` treats `heading` (h1-h3) AND `subheading`
  (h4-h6) as chapter boundaries; the heading text itself is never pushed into
  the chapter text (structural, not prose). Digit-only titles keep the
  `Розділ N` naming for both kinds. Empty chapters (consecutive headings with
  no paragraphs between) are dropped, as today.
- Front matter before the first heading keeps the default `Початок` title.
- The existing test `public_book_urls_and_chapter_boundaries` is updated to the
  new expectations; new tests cover subheading breaks, heading text exclusion,
  and consecutive-heading empty-chapter dropping.
- Existing projects are NOT migrated: re-create the project from the book
  (delete + "Create audiobook") to pick up the new splitting.
- Out of scope (noted): the per-page `headings` metadata column still records
  only `heading` blocks; speaker-label paragraphs (e.g. a lone `ФЕРН` line)
  remain ordinary clips.

## Capabilities

- `clip-segmentation`: added requirement (chapter boundaries from all heading
  levels; headings never synthesized).

## Impact

`bot/src/books.rs` only (+ tests). Jetson bot rebuild + redeploy; re-import of
affected books. No Python, no node, no schema changes.
