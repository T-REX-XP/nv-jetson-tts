# Tasks

## 1. Backend

- [x] 1.1 Studio projects list query LEFT JOINs `library_books ON project_id = studio_projects.id`; the payload gains `book_id` + `has_cover` per project (null/false when unlinked or coverless).
- [x] 1.2 Tests: linked project with cover reports `book_id` + `has_cover=true`; unlinked project reports null/false; coverless linked book reports `has_cover=false`. (`GET /api/books/{id}/cover` already exists — no change.)

## 2. Frontend

- [x] 2.1 Projects list renders a poster `<img src="/api/books/{book_id}/cover">` when `has_cover`, a placeholder otherwise; class-based styling only (CSP `style-src 'self'`), reusing existing CSS classes where possible.
- [x] 2.2 `drawBook` header renders the cover beside title/author under the same rules.
- [x] 2.3 `node --check` on changed JS + both-way id audit (every JS-referenced id exists in its HTML; no new unreferenced ids).

## 3. Wrap-up

- [x] 3.1 Battery (cargo fmt --check / clippy -D warnings / cargo test --locked, node --check, doc links) + Jetson bot rebuild/deploy + live verify (poster visible in studio for a linked book) + archive.

Deploy note 2026-12-24: Jetson rebuilt at 3b1af3a (ver 2026.12.24.85); GET /api/studio/projects verified live — Хороша сестра book_id 546 has_cover true, Ігри Немезиди 534/true, Сад кісток 550/true.
