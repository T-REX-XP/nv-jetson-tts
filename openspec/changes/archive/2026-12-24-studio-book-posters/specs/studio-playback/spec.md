# studio-playback Delta

## ADDED Requirements

### Requirement: Studio projects display book posters

The Audiobook Studio SHALL display the linked book's poster in the projects
list and in the book header whenever the project is linked to a library book
that has a cover.

#### Scenario: Linked project with cover

- **WHEN** a studio project is linked to a library book
  (`library_books.project_id`) that has a cover
- **THEN** the projects list and the book header render the poster served by
  `GET /api/books/{id}/cover`

#### Scenario: Unlinked or coverless project

- **WHEN** the project has no linked book or the linked book has no cover
- **THEN** a placeholder is rendered and no cover request is made
