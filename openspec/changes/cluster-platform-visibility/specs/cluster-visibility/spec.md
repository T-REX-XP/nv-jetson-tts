## ADDED Requirements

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
