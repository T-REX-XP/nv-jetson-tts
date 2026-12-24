# studio-playback Specification

## Purpose

TBD - created by archiving change studio-clip-playback. Update Purpose after archive.

## Requirements

### Requirement: Inline clip playback

The Studio clip list SHALL offer a play control on each rendered clip that
plays that clip's audio through the authenticated audio endpoint, and SHALL
visually mark the clip currently playing; unrendered clips SHALL show a
disabled control.

#### Scenario: Play a rendered clip

- **WHEN** the admin presses the play control of a clip in state completed
- **THEN** the clip's audio plays and the clip is highlighted until stopped

### Requirement: Chapter play-all

The Studio SHALL offer a per-chapter play-all control that sequentially plays
every rendered clip of the chapter in ordinal order, highlighting the clip
currently playing, skipping unrendered clips, and stopping on demand.

#### Scenario: Play a whole chapter

- **WHEN** the admin presses play-all on a chapter with rendered clips
- **THEN** the rendered clips play in order, auto-advancing, with exactly one
  audio stream active at any time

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
