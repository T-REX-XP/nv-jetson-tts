# cluster-visibility Delta

## ADDED Requirements

### Requirement: Full engine catalog with availability

The engines listing SHALL include every registered engine — including
implemented remote engines that no node currently advertises — plus any
engine id a node advertises beyond the registry, each with the nodes it is
available on. Studio engine dropdowns and job routing continue to offer only
dispatchable engines.

#### Scenario: Implemented engine without a deployment is listed

- **WHEN** `mova-tts` is registered but its sidecar is not running on any
  node
- **THEN** the Engines & limits page lists `mova-tts` with an empty
  availability list ("not deployed"), and studio dropdowns do not offer it

#### Scenario: Node-advertised engine widens the catalog

- **WHEN** a node's health advertises an engine id missing from the registry
- **THEN** the catalog lists it with that node in its availability

### Requirement: Consistent build version across nodes

Every node (coordinator and workers) SHALL report the same build version
string for the same build: `YYYY.MM.DD.<build>`, derived at build time from
the built commit's UTC date and its monotonic commit count, baked into the
bot binary and the worker image. Manual per-node version overrides remain
supported but are not required for consistency.

#### Scenario: Same build reports identically everywhere

- **WHEN** the coordinator binary and all worker images are built from the
  same commit
- **THEN** `/api/state` shows one identical version string for the
  coordinator and every online node

#### Scenario: Drift is visible

- **WHEN** one node still runs an older build
- **THEN** its reported version differs from the coordinator's in the nodes
  page system report

### Requirement: System report does not duplicate live tiles

The node card system report SHALL NOT repeat information shown as a live
metric tile on the same card (memory, disk); it SHALL keep build version, SoC
platform detail, and uptime.

#### Scenario: No duplicated memory row

- **WHEN** a node card renders with a memory tile
- **THEN** the system report below it contains no memory row
