# Proposal: book library + compute nodes UI density, remove-book action, catalog posters

## Why

User feedback on the live Book library page (2026-12-24 screenshot):
1. There is **no remove book button** — books can only be Archived, never deleted.
2. The **book cards are far too large** — posters and padding consume most of the screen.
3. The **UABooks catalog tab has no posters** (the My books tab has them).
4. The **Compute nodes page is super big** and consumes screen space; it must be optimized.

## What changes

- **Remove book**: `DELETE /api/books/{id}` in bot/src/books.rs — 404 unknown id; 409 when
  the book is linked to a studio project (`project_id` set — the project must be removed
  first, protecting rendered work); otherwise deletes the book row and its `library_pages`.
  UI: a "Remove" button next to "Archive" on each book card (books.js) with a confirm
  dialog; the card disappears on success, errors notify inline.
- **Compact book cards**: books.css — smaller poster, tighter padding/margins, reduced
  description clamp; target roughly half the current card height while keeping title,
  author, meta, progress and all action buttons visible. Class-based only (CSP).
- **Catalog posters**: investigate the catalog HTML fetched by `catalog()` (books.rs) for
  poster images; if present, extract the poster URL into the catalog payload and render it
  in the catalog list (books.js) with a placeholder fallback; if the catalog HTML has no
  images, derive posters from the book page/known poster URL pattern and document it.
- **Compact compute nodes page**: style.css / app.js — reduce node-card padding, tile sizes
  and gaps so more nodes fit per screen; every existing data point stays visible.
- No schema changes; no Python changes; no node/agent changes.

## Capabilities

None at spec level (skip_specs) — UI density + one admin action; spec delta can be added
at archive if the workflow requires it.

## Impact

bot/src/books.rs (DELETE route + tests), bot/web/{books.js, books.css, books.html?},
bot/web/{app.js, style.css} (nodes page), tests in books.rs. Jetson bot rebuild + redeploy
to verify live. No CM5/148 impact.
