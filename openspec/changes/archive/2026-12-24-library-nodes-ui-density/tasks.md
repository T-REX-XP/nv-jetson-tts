# Tasks

## 1. Remove book

- [x] 1.1 `DELETE /api/books/{id}` in bot/src/books.rs: 404 unknown; 409 when `project_id` is set (linked studio project must be removed first); otherwise delete `library_pages` rows then the book row, in a transaction. Tests: happy path removes book+pages; unknown id 404; linked book 409 and nothing deleted.
- [x] 1.2 books.js: "Remove" button next to "Archive" on each My-books card; confirm dialog before the DELETE; on success the card disappears (re-render list); on error (incl. 409) notify inline with the server message. Admin header via the existing AppUI.request pattern.

## 2. Compact book cards

- [x] 2.1 books.css: reduce poster size, card padding/margins, description clamp and gaps — target ~50% card height reduction; all information and buttons remain visible and clickable; class-based only (CSP style-src 'self'), zero inline styles.

## 3. Catalog posters

- [x] 3.1 Investigate the catalog HTML in books.rs `catalog()`: extract poster image URLs into the catalog payload (per item) if present; otherwise derive from the site's poster URL pattern and document the choice in code.
- [x] 3.2 books.js: render the poster in catalog rows (img + placeholder fallback on error/absent); lazy loading.

## 4. Compact compute nodes page

- [x] 4.1 style.css + app.js: reduce node-card padding, stat-tile sizes and gaps so roughly twice as many nodes fit per screen; every existing data point (status, platform chip, engines, memory, jobs, system report, footer actions) stays visible; class-based only.

## 5. Wrap-up

- [x] 5.1 Battery: cargo fmt --check / clippy -D warnings / cargo test --locked (bot/), node --check on changed JS, both-way id audit, zero inline styles, doc links. Commit + push (main session), Jetson rebuild + live verify (remove a test book, compact layout, catalog posters, nodes page), archive.

Deploy note 2026-12-24: Jetson rebuilt at 3b1af3a; live checks — DELETE 999999 -> 404, DELETE 546 (Studio-linked) -> 409 with book intact, catalog poster proxy /api/books/catalog/poster/551 -> 200 image/jpeg JFIF. Compact layouts live for user review.
