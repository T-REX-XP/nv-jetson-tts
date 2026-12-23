# Spec Delta — book-direction (modified capability)

## ADDED Requirements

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
