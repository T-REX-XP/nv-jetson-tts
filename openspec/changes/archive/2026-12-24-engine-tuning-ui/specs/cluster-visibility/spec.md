# cluster-visibility Delta

## ADDED Requirements

### Requirement: Engines page exposes per-engine tuning controls

The engines page SHALL render tuning controls for each engine from the
capabilities map carried in `/api/state`, and SHALL save them through the
engines config endpoint.

#### Scenario: Controls reflect the capabilities map

- **WHEN** an engine supports tuning keys
- **THEN** its row offers exactly those controls with their current values

#### Scenario: Engine without tunables

- **WHEN** an engine supports no tuning keys
- **THEN** no tuning panel is rendered for it
