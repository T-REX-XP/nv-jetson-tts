# studio-playback Delta

## ADDED Requirements

### Requirement: The Studio guides directing as a gated step pipeline

The Audiobook Studio SHALL present audiobook creation as seven ordered steps
(book & chapters, extract cast, map voices, direct, review, sound design,
render & export) with one step visible at a time, and SHALL gate navigation on
each step's output as reported by the server.

#### Scenario: Blocked step shows its hint

- **WHEN** a step's required output does not exist yet (e.g. no cast extracted)
- **THEN** Next is disabled for that step and the server-provided hint explains
  what is missing

#### Scenario: Completed steps stay revisitable

- **WHEN** a step's output exists
- **THEN** the step shows a done checkmark and remains clickable

#### Scenario: Rendering only in the final step

- **WHEN** the user is on any step before render & export
- **THEN** no bulk render buttons are offered; per-clip audition playback
  remains available

#### Scenario: Status is server-computed

- **WHEN** the client needs step status
- **THEN** it reads `GET /api/studio/projects/{id}/pipeline` rather than
  re-deriving gates from scattered payloads
