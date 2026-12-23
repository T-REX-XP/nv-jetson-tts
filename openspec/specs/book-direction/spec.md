# book-direction Specification

## Purpose

Defines how book direction runs behave across their lifecycle: initial direction, on-demand re-runs, preservation of manual cast decisions, and what happens to already-rendered audio.

## Requirements

### Requirement: Direction re-run on demand
The system SHALL allow a user to re-run book direction on an already-directed book, for the whole book or selected chapters, with an explicit provider and model choice.

#### Scenario: Force re-run accepted
- **WHEN** a user triggers Direct book on a book whose analysis state is `ready` with the force flag set
- **THEN** the system re-runs the chosen provider and saves the new plan instead of refusing

#### Scenario: Re-run without force still refused
- **WHEN** a user triggers Direct book on a directed book without the force flag and without chapter scope
- **THEN** the system refuses with the existing "book is directed" conflict

### Requirement: Manual cast overrides survive re-runs
The system SHALL preserve per-speaker engine/voice assignments that a user edited manually, across subsequent direction re-runs.

#### Scenario: Override wins over automatic mapping
- **WHEN** a speaker's engine/voice was manually edited before a re-run
- **THEN** the saved plan keeps that assignment for that speaker, even if the automatic mapper would choose a different voice

#### Scenario: Override for unknown speaker is ignored
- **WHEN** a stored override names a speaker absent from the new plan
- **THEN** the override is not applied and the plan assignment stands

### Requirement: Stale render invalidation on re-run
The system SHALL invalidate rendered audio only for clips whose speaker, voice, or text changed in a re-run.

#### Scenario: Changed clip re-renders
- **WHEN** a re-run changes a clip's speaker or voice
- **THEN** that clip's rendered audio is invalidated and queued for re-render

#### Scenario: Unchanged clip keeps audio
- **WHEN** a re-run leaves a clip's speaker, voice, and text identical
- **THEN** its existing rendered audio remains valid

### Requirement: Original text verification preserved
The system SHALL keep rejecting any direction plan that alters the original book text or clip order, on initial runs and re-runs alike.

#### Scenario: Text alteration rejected
- **WHEN** a re-run plan's joined clip text differs from the source text
- **THEN** the save is rejected and the previous plan remains in effect

### Requirement: Speech tags are metadata, not audio
The system SHALL store speech tags («— запитала Олена.») as attribution metadata attached to the spoken clip and SHALL NOT save them as synthesizable clips.

#### Scenario: Tag not synthesized
- **WHEN** a direction plan splits a source clip into spoken dialogue and a speech tag
- **THEN** only the spoken piece becomes a renderable clip; the tag is stored as metadata on it

#### Scenario: Text verification reconstructs source
- **WHEN** a plan is saved
- **THEN** the original-text verification compares the source clip text against the spoken pieces plus their tag metadata, so tags are preserved without being voiced

#### Scenario: Tag visible in Studio
- **WHEN** a directed clip has tag metadata
- **THEN** the Studio shows the tag as an annotation on the clip, not as a separate row
