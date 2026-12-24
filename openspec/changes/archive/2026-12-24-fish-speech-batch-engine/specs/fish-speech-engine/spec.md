# fish-speech-engine Delta

## MODIFIED Requirements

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
