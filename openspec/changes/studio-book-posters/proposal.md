# Proposal: book posters in the Audiobook Studio

## Why

The user asked that the Audio books section and the Audiobook Studio both show
book posters. The library backend already stores covers (`library_books.cover`
BLOB + `cover_type`, fetched from `{SITE}/posters/{id}.jpg`) and serves
`GET /api/books/{id}/cover`; the books page renders them. The studio side shows
no poster anywhere: the projects list and the book header (`drawBook` in
studio.js) render text only.

## What changes

- Studio projects payload gains poster info via the EXISTING link
  `library_books.project_id -> studio_projects.id` (populated by the books-page
  "Create audiobook" flow, books.rs `UPDATE library_books SET project_id=?2`).
  **No schema migration**: a LEFT JOIN exposes `book_id` + `has_cover` per
  project, and the UI reuses `GET /api/books/{id}/cover` for the image bytes.
- Projects list renders a poster thumbnail per project (placeholder when the
  project is unlinked or the book has no cover).
- `drawBook` header renders the cover beside title/author.
- Spec: `studio-playback` gains the poster requirement.

## Capabilities

- `studio-playback`: added requirement (posters in the projects list and the
  book header).

## Impact

`bot/src/studio.rs` (query + payload + tests), `bot/web/studio.js` (+ a
class-based style reusing existing CSS, CSP `style-src 'self'` respected). No DB
migration, no Python changes; Jetson bot rebuild + redeploy to verify live.
