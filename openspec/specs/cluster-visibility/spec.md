# cluster-visibility Specification

## Purpose

TBD - created by archiving change cluster-platform-visibility. Update Purpose after archive.

## Requirements

### Requirement: Node platform reporting

Each cluster node SHALL report `platform: {arch, soc, accelerator}` in its
health payload, where `accelerator` is `npu`, `gpu`, or `cpu`, detected by
fail-soft filesystem/tool checks; the cluster UI SHALL show a platform badge
per node.

#### Scenario: Node without NPU driver

- **WHEN** a node's kernel exposes no `/dev/rknpu` and no CUDA device
- **THEN** the node reports `accelerator: "cpu"` and the UI shows a CPU badge

#### Scenario: Agent probe failure

- **WHEN** platform detection reads fail on some node
- **THEN** the agent still starts and reports the fields it could detect

### Requirement: Per-node engine visibility

The cluster UI SHALL show each node's advertised engines, and the
documentation SHALL explain that engine availability is probe-based per node
(model files present and accelerator capable), so differing model lists
between nodes are expected behavior.

#### Scenario: Engines differ between nodes

- **WHEN** two nodes report different engine lists
- **THEN** each node's card shows its own engines and the linked doc
  explains the probe-based rule

### Requirement: Admin engine ignore list

The system SHALL store an admin-managed ignore list of engine ids (settings
key `engine_ignorelist`), editable via a validated API, and user-facing
engine dropdowns SHALL exclude ignored engines; cluster routing and render
dispatch SHALL NOT change. Invalid engine ids SHALL be rejected with 400.

#### Scenario: Ignored engine hidden

- **WHEN** an engine id is on the ignore list
- **THEN** the voices endpoint, casting engines list and cast editor omit it
- **AND** existing render routing is unchanged

#### Scenario: Unknown engine id rejected

- **WHEN** the admin saves an ignore list containing an unknown engine id
- **THEN** the API responds 400 and nothing is stored

### Requirement: Gender badges in voice selection

Voice dropdowns and catalog tables SHALL show a gender indicator for each
voice from the catalog gender field (male, female, or unknown).

#### Scenario: Voice picker shows gender

- **WHEN** a voice dropdown renders catalog voices
- **THEN** each option and row shows the gender indicator

### Requirement: Node system report

Each node's health payload SHALL include its software version alongside the
existing platform/telemetry fields, and the nodes UI SHALL render a compact
per-node system report (version, CPU arch and SoC, disk free/total, memory
used/total, uptime).

#### Scenario: Report visible

- **WHEN** the nodes page renders an online node
- **THEN** its card shows the version, arch/SoC, disk, memory and uptime
  reported by that node's health payload

### Requirement: Studio engine list is the node union

The studio-facing engine list SHALL be the union of the coordinator's own
engines and every online node's advertised engines, refreshed from health
without a restart; engines without a static registry entry SHALL still appear
(with id-derived metadata) and SHALL be selectable where the catalog or the
node provides voices for them.

#### Scenario: Node offers an unregistered engine

- **WHEN** an online node advertises an engine id absent from the bot's
  static registry
- **THEN** the studio engine list contains that engine and names the node
  offering it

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

### Requirement: Ignore and restore engines from the engines page

The Engines & limits page SHALL let the operator ignore any listed engine
directly from its row and SHALL list ignored engines in a dedicated section
with a restore action; both use the same validated ignore-list setting as the
studio, and restored engines reappear everywhere immediately.

#### Scenario: Ignore an engine from its row

- **WHEN** the operator presses Ignore on an engine row
- **THEN** the engine disappears from the catalog table and studio dropdowns
  and appears in the Ignored engines section

#### Scenario: Restore an ignored engine

- **WHEN** the operator presses Restore on an ignored engine
- **THEN** it is removed from the ignore list and offered again where its
  availability allows

### Requirement: Managed engines load and unload from the engines page

An engine whose node runs it through a controllable sidecar SHALL be
loadable and unloadable from the Engines & limits page per node; unloading
frees the node's resources and removes the engine from the offer list until
it is loaded again. Ignore/restore actions SHALL NOT lock the other engines'
controls at any point.

#### Scenario: Unload mova-tts to free the board

- **WHEN** the operator presses Unload for mova-tts on orange-pi-cm5
- **THEN** the sidecar stops, the node's free memory grows by roughly the
  model's footprint, mova-tts leaves the node's advertised engines and studio
  dropdowns, and every other engine's buttons stay clickable throughout

#### Scenario: Load it back

- **WHEN** the operator presses Load for mova-tts on orange-pi-cm5
- **THEN** the sidecar starts, and once healthy the node advertises mova-tts
  again and jobs for it resume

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
