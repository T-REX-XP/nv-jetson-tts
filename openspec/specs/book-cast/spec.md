# book-cast Specification

## Purpose

Defines book-level cast extraction: producing a stable, editable character list with metadata, and how downstream mapping and attribution consume it.

## Requirements

### Requirement: Cast extraction on demand

The system SHALL extract a book-level cast (canonical name, aliases, gender, age, prominence, description) from sampled chapters using the configured direction provider, when the admin triggers extraction for a book.

#### Scenario: Extraction produces a cast table
- **WHEN** an admin runs cast extraction on a book with a configured provider
- **THEN** a cast table is stored with one row per detected character, including gender where the provider could determine it

#### Scenario: Offline fallback
- **WHEN** no cloud provider is configured or reachable
- **THEN** extraction falls back to local name/lexicon cues and marks rows as low-confidence rather than failing

### Requirement: Admin-editable cast table

The cast table SHALL be editable in the admin center, and manual edits SHALL win over extracted values on subsequent runs.

#### Scenario: Edit persists
- **WHEN** an admin corrects a character's gender or merges aliases
- **THEN** later direction runs and mapping use the corrected values

#### Scenario: Re-extraction does not clobber edits
- **WHEN** an admin re-runs extraction after manual edits
- **THEN** manually edited fields are preserved and conflicts are flagged for review

### Requirement: Cast metadata feeds mapping

Voice mapping SHALL consume cast-table gender/age when present, with precedence: manual pin > cast table > local inference.

#### Scenario: Cast gender drives voice choice
- **WHEN** the cast table marks a character female
- **THEN** mapping hard-filters to female voices for that character (subject to availability)

### Requirement: Cloud use is explicit opt-in

No book text SHALL be sent to a cloud provider unless the admin explicitly selected a cloud provider for that book or globally.

#### Scenario: Local-only default
- **WHEN** no cloud provider is configured
- **THEN** extraction and direction run locally and no text leaves the LAN

### Requirement: Extraction staleness detection

The system SHALL detect when the sampled book text changed since the last extraction and offer re-extraction.

#### Scenario: Text changed since extraction
- **WHEN** the book's sampled text hash differs from the stored extraction hash
- **THEN** the cast table is marked stale in the UI with a re-extract action
