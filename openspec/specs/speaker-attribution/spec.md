# speaker-attribution Specification

## Purpose

Defines how speakers are identified in book direction: what evidence may assign a speaker, how confidence is expressed, and how uncertain lines are reviewed instead of silently saved.

## Requirements

### Requirement: Evidence-based speaker assignment

Speaker assignment SHALL rely on explicit evidence: speech-tag anchors, cast-context model output, or turn-taking between known-distinct speakers.

#### Scenario: Anchor always wins
- **WHEN** a speech tag explicitly names the speaker
- **THEN** that speaker is assigned regardless of model output

#### Scenario: No blind inheritance
- **WHEN** a dialogue line has no tag and no turn-taking evidence between distinct known speakers
- **THEN** the line is NOT assigned to the previous speaker by default; it is marked low-confidence

#### Scenario: Turn-taking between distinct speakers
- **WHEN** unattributed lines alternate between two already-identified distinct speakers
- **THEN** turn-taking may assign the alternating speaker

### Requirement: Cast-context model calls

Model-based attribution SHALL receive the book's cast list and recent dialogue turns as context, batched per chapter.

#### Scenario: Cast list provided
- **WHEN** a cast table exists for the book
- **THEN** attribution prompts include canonical names and aliases so the model resolves to canonical identities

### Requirement: Per-line confidence

Every directed dialogue line SHALL carry a confidence level derived from its evidence (anchor, model+cast agreement, model only, rules only, none).

#### Scenario: Confidence recorded
- **WHEN** a plan is saved
- **THEN** each dialogue clip records its confidence and the evidence method

### Requirement: Review queue for low-confidence lines

Lines below the confidence threshold SHALL surface in a Studio review queue instead of being treated as final; admin confirmations and corrections SHALL be stored as overrides used by future runs.

#### Scenario: Low-confidence line queued
- **WHEN** a directed line's confidence is below the threshold
- **THEN** it appears in the review queue with its suggested speaker and evidence

#### Scenario: Correction becomes override
- **WHEN** an admin corrects a queued line's speaker
- **THEN** the correction is stored and applied to future direction runs of that book

### Requirement: Original text verification unchanged

Attribution changes SHALL NOT alter the original-text and clip-order verification on save.

#### Scenario: Verification still enforced
- **WHEN** any plan (any confidence mix) is saved
- **THEN** text/order verification runs exactly as before
