# ukrainian-front-end Delta

## ADDED Requirements

### Requirement: Stress chain stages are runtime-tunable per engine

An administrator SHALL be able to toggle the frontend stages (neural stress,
dictionary stress, verbalizer, inter-part pause) per engine from the
coordinator UI without SSH or a worker restart; unset keys SHALL preserve the
environment-derived defaults.

#### Scenario: Toggle takes effect on the next job

- **WHEN** the admin saves a tuning change for an engine
- **THEN** the next job rendered by a worker for that engine uses the new
  configuration

#### Scenario: Unknown key or engine rejected

- **WHEN** a PUT names an unknown engine or tuning key
- **THEN** the request fails with 400 and nothing is stored

#### Scenario: Unset keys keep env behavior

- **WHEN** no tuning is stored for an engine
- **THEN** the worker behaves exactly as before this change (env-derived
  defaults)
