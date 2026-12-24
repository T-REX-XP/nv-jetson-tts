# fish-speech-engine Specification

## Purpose

Records the gate decision for the fish-speech 1.5 Ukrainian engine: the
feasibility spike measured RTF far above the agreed threshold on the CM5, so
no fish-speech engine, sidecar, or dependency was added to the system. This
spec keeps that negative decision enforceable and states the only path to
reopening it.

## Requirements

### Requirement: fish-speech engine stays unexposed until the gate passes

The `fish-speech-uk` engine SHALL be exposed only as a batch-lane sidecar
engine on nodes running its sidecar, only while the sidecar answers its
health check with the shared token, and SHALL NOT be the default for any
voice or project. The original ≤ 20 CM5 RTF gate was overridden by the user
on 2026-12-24; the measured RTF 44.04 stands as the engine's expected speed.

#### Scenario: Engine absent from studio

- **WHEN** the sidecar is not running on any node
- **THEN** `fish-speech-uk` is not offered and existing engines are
  unaffected

#### Scenario: Reopening the engine

- **WHEN** a future change re-measures the model on the CM5 with a repository
  script and records a median RTF of at most 20 under `results/`
- **THEN** a follow-up change may promote the engine beyond the batch lane,
  and this spec is updated to describe it

#### Scenario: Engine offered only with a healthy sidecar

- **WHEN** the fish-speech sidecar is stopped on the CM5
- **THEN** no node advertises `fish-speech-uk`, the engines page lists it as
  not deployed with a Load control, and the studio dropdowns do not offer it

#### Scenario: Explicit batch render

- **WHEN** a job is created with engine `fish-speech-uk` and the sidecar is
  healthy
- **THEN** the CM5 renders it through the sidecar's streaming endpoint at the
  recorded RTF scale, and the job's normal lifecycle applies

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
