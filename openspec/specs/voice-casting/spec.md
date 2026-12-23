# voice-casting Specification

## Purpose

Defines the voice metadata registry, the automatic gender-aware character→voice mapping behavior (as shipped), and the admin management surface for tuning it.

## Requirements

### Requirement: Voice metadata registry

The system SHALL maintain a curated catalog entry for every engine voice with gender, language, quality tier, and backend metadata, shared by the direction pipeline and the admin console.

#### Scenario: Catalog covers available engines
- **WHEN** a cluster engine is online
- **THEN** its voices have catalog entries with valid gender and language values

### Requirement: Gender-aware automatic mapping

The system SHALL assign one voice per character using hard constraints (available engines, book language, confident inferred gender) and scored preferences (quality tier for prominent characters, distinct voices, soft gender match).

#### Scenario: Confident gender hard-filters
- **WHEN** a character's gender is inferred with high confidence (lexicon, patronymic, verb agreement, pronoun, or override)
- **THEN** only voices of that gender are candidates, unless none exist (then the assignment proceeds and is flagged relaxed)

#### Scenario: Distinct voices
- **WHEN** two characters share a gender and enough matching voices exist
- **THEN** they receive different voices

#### Scenario: Narrator default preserved
- **WHEN** no narrator pin is configured
- **THEN** the narrator keeps the legacy default (Supertonic M1 when available, else liltts Siren) subject to the language filter

### Requirement: Override precedence

Manual pins SHALL take precedence over automatic mapping, in the order: request-scoped/admin-saved pin > env/file override > automatic mapping.

#### Scenario: Pin wins
- **WHEN** an admin pins a character to a specific engine/voice
- **THEN** direction runs assign exactly that voice while the engine is available

#### Scenario: Gender conflict flagged
- **WHEN** high-confidence gender signals disagree for a character
- **THEN** the plan output flags the conflict for admin review instead of hiding it

### Requirement: Admin management without restart

The admin center SHALL allow viewing the catalog and active config, and saving weights, cast overrides, and narrator pins that take effect on the next direction run without a service restart.

#### Scenario: Save applies to next run
- **WHEN** an admin saves new weights or overrides in the admin center
- **THEN** the next direction run (coordinator-local or worker) uses them

#### Scenario: Invalid config rejected
- **WHEN** an admin saves a weight that is not a number or a pin referencing an unknown engine/voice
- **THEN** the save is rejected with a validation error and the previous config remains active

#### Scenario: Config persists
- **WHEN** the coordinator restarts
- **THEN** admin-saved casting config is still active
