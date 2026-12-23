# ukrainian-front-end Specification

## Purpose

TBD - created by archiving change ukrainian-front-end-completion. Update Purpose after archive.

## Requirements

### Requirement: Verbalization stage

The shared Ukrainian front-end SHALL verbalize numbers, dates, times,
currencies and digit runs to Ukrainian words (lilnormalizer-uk) BEFORE stress
marking, with sentence batching and a sentence cache; the stage SHALL be
disablable via `TTS_VERBALIZER=off` and SHALL pass text through unchanged on
any internal failure.

#### Scenario: Year in narration

- **WHEN** a clip contains "у 1985 році"
- **THEN** the synthesized text contains the year verbalized in Ukrainian
  words, stress-marked by the following stage

#### Scenario: Verbalizer failure

- **WHEN** the verbalizer model errors or is missing
- **THEN** synthesis proceeds with the original text and the skip is logged

### Requirement: Verbalizer golden-set evidence

A repository script SHALL run a golden set (numbers with declension, years,
dates, times, currency, digit runs) through the front-end and commit the
before/after text plus latency under results/verbalizer/; the integration
SHALL NOT land without this evidence.

#### Scenario: Golden set committed

- **WHEN** the verbalizer integration is reviewed
- **THEN** results/verbalizer/ contains machine-generated before/after
  evidence for every golden case

### Requirement: mova-tts batch engine gated by RTF

The mova-tts GGUF engine SHALL run as an isolated CM5 sidecar and SHALL be
enabled only if a measured median CPU RTF of at most 20 on the reference
paragraph set is committed under results/mova-tts/; otherwise the change
records a negative result and the engine is not registered.

#### Scenario: Gate passes

- **WHEN** the measured median RTF is at most 20
- **THEN** the engine appears in the studio for batch rendering with curated
  narrator voices

#### Scenario: Gate fails

- **WHEN** the measured median RTF exceeds 20
- **THEN** results/mova-tts/ records the measurement and no engine is
  registered
