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
