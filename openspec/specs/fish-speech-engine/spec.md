# fish-speech-engine Specification

## Purpose

Records the gate decision for the fish-speech 1.5 Ukrainian engine: the
feasibility spike measured RTF far above the agreed threshold on the CM5, so
no fish-speech engine, sidecar, or dependency was added to the system. This
spec keeps that negative decision enforceable and states the only path to
reopening it.

## Requirements

### Requirement: fish-speech engine stays unexposed until the gate passes

The system SHALL NOT expose a `fish-speech-uk` engine, SHALL NOT deploy a
fish-speech sidecar, and the main worker image SHALL NOT gain torch or
fish-speech dependencies unless a measurement recorded by a repository script
under `results/` shows a median CM5 CPU RTF of at most 20 on the reference
paragraph set. The 2026-12-23 spike measured a median RTF of 44.04 (fp32, 4×
Cortex-A76, upstream v1.5.0 inference code), so the engine SHALL NOT be
offered in the studio, and no sidecar container SHALL exist, until a future
change re-measures and passes the gate.

#### Scenario: Engine absent from studio

- **WHEN** the studio lists available engines today
- **THEN** `fish-speech-uk` is not offered and existing engines are
  unaffected

#### Scenario: Reopening the engine

- **WHEN** a future change re-measures the model on the CM5 with a repository
  script and records a median RTF of at most 20 under `results/`
- **THEN** a follow-up change may introduce the sidecar engine, and this spec
  is updated to describe it

### Requirement: Non-commercial license recorded before any enablement

If the engine is ever enabled, the documentation SHALL first record the
skypro1111/fish-speech-1.5-ukrainian model's CC BY-NC-SA 4.0 license with an
explicit non-commercial note in docs/model-licenses.md.

#### Scenario: License check

- **WHEN** the engine documentation is reviewed for enablement
- **THEN** the license entry names the model, the license and the
  non-commercial restriction

### Requirement: Measured performance evidence committed

The spike's machine-generated RTF evidence and its decision outcome SHALL be
committed: `results/fishspeech/rtf-cm5.json` produced by
`src/benchmarks/fishspeech_rtf_cm5.py`, recording the STOP decision at median
RTF 44.04 against the ≤ 20 gate.

#### Scenario: Gate decision recorded

- **WHEN** the spike evidence is reviewed
- **THEN** `results/fishspeech/rtf-cm5.json` contains the RTF measurements
  and the stop decision
