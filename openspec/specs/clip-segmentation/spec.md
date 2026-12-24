# clip-segmentation Specification

## Purpose

Defines how imported book text becomes Studio clips: character limits, sentence-boundary-aware breaking, fragment merging, and dialogue cohesion.

## Requirements

### Requirement: Sentence-aware clip splitting
The system SHALL split chapter text into clips at sentence boundaries near the configured character limit instead of arbitrary word boundaries.

#### Scenario: Sentence preserved whole
- **WHEN** a sentence fits within the character limit
- **THEN** it is never torn across two clips

#### Scenario: Hard cap respected
- **WHEN** a single sentence exceeds the character limit
- **THEN** it is split at the nearest clause or word boundary within the limit and the split is flagged for review

### Requirement: Short fragment merging
The system SHALL merge a trailing clip fragment that is much shorter than the limit into the previous clip when the combined length stays within a bounded overage.

#### Scenario: Tail fragment merged
- **WHEN** the last clip of a paragraph is under the merge threshold (default 120 characters)
- **THEN** it is appended to the previous clip if the result stays under limit + overage allowance (default 200 characters)

### Requirement: Dialogue and tag cohesion
The system SHALL keep a dialogue line and its speech tag in the same import clip whenever they are on the same source line.

#### Scenario: Tag stays with dialogue
- **WHEN** a source line contains «— Dialogue! — сказав Ім'я.»
- **THEN** the import clip contains the whole line, not a split between dialogue and tag

### Requirement: Character limit preserved
The system SHALL keep the configured per-clip character cap as a hard limit for synthesis inputs, with only the bounded merge overage allowed.

#### Scenario: Cap enforced
- **WHEN** any clip is created
- **THEN** its length never exceeds the cap plus the merge overage allowance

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
