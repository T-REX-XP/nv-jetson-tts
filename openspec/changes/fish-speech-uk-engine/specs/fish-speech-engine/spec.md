## ADDED Requirements

### Requirement: Batch-only fish-speech engine on CM5

The system SHALL expose a `fish-speech-uk` engine (Ukrainian, batch tier)
implemented by an optional sidecar container on the CM5, gated by a measured
CPU RTF of at most 20 on the reference paragraph set; the main worker image
SHALL NOT gain torch or fish-speech dependencies.

#### Scenario: Sidecar renders a chapter

- **WHEN** the studio renders a chapter with engine `fish-speech-uk`
- **THEN** the worker forwards the clips to the sidecar over HTTP and stores
  the returned audio with the job's normal lifecycle

#### Scenario: Sidecar absent

- **WHEN** the sidecar container is not running
- **THEN** the engine is not offered in the studio engine list and existing
  engines are unaffected

### Requirement: Non-commercial license recorded

The system documentation SHALL record the model's CC BY-NC-SA 4.0 license
with an explicit non-commercial note in docs/model-licenses.md before the
engine is enabled.

#### Scenario: License check

- **WHEN** the engine documentation is reviewed
- **THEN** the license entry names the model, the license and the
  non-commercial restriction

### Requirement: Measured performance evidence

The change SHALL commit machine-generated RTF evidence under
results/fish-speech/ produced by a repository script on the CM5, including
the decision outcome of the feasibility gate.

#### Scenario: Gate decision recorded

- **WHEN** the spike runs
- **THEN** results/fish-speech/ contains the RTF measurements and the
  proceed/stop decision
