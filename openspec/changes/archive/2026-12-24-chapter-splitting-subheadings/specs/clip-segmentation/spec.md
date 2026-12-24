# clip-segmentation Delta

## ADDED Requirements

### Requirement: Chapter boundaries come from all heading levels and headings are never synthesized

The book-to-studio import SHALL start a new chapter at every crawler heading
block — `heading` (h1-h3) and `subheading` (h4-h6) alike — and SHALL NOT
include heading text in the chapter text sent to synthesis.

#### Scenario: Subheading starts a chapter

- **WHEN** a crawled page contains an h4-h6 block between paragraphs
- **THEN** the paragraphs before it form a chapter and the paragraphs after it
  form a new chapter titled by the subheading text

#### Scenario: Heading text excluded from clips

- **WHEN** any heading or subheading block is processed
- **THEN** its text appears only as the chapter title, never inside a
  chapter's text (so it is never read aloud as a narrator clip)

#### Scenario: Front matter keeps the default title

- **WHEN** paragraphs appear before the first heading block
- **THEN** they form a chapter titled `Початок`

#### Scenario: Consecutive headings

- **WHEN** two heading blocks appear with no paragraphs between them
- **THEN** no empty chapter is created; the later heading supplies the title
