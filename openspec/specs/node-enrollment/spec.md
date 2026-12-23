# node-enrollment Specification

## Purpose

TBD - created by archiving change auto-node-capabilities. Update Purpose after archive.

## Requirements

### Requirement: Roles are auto-detected

A cluster agent SHALL compute its roles at startup from detected
capabilities (tts: at least one loadable TTS engine; transcode: ffmpeg plus a
hardware encoder; storage: a configured readable storage directory). The CLI
roles argument SHALL be an optional override, defaulting to auto-detection.

#### Scenario: Capable node enrolls without flags

- **WHEN** an agent starts with no --roles override on a machine with TTS
  models and ffmpeg
- **THEN** it requests roles tts and transcode without operator input

### Requirement: Tickets approve nodes, not roles

An enrollment ticket SHALL authorize enrolling a node (single-use token)
without pre-approving a role list; the coordinator SHALL store the node's
detected roles. Tickets created by older coordinators with explicit role
lists SHALL still be honored during a transition window.

#### Scenario: Enroll with a bare token

- **WHEN** an agent enrolls with a token from a role-less ticket
- **THEN** registration succeeds with the agent-detected roles

#### Scenario: Legacy ticket still works

- **WHEN** an agent requests roles against a legacy ticket with an explicit
  role list
- **THEN** the existing role validation applies

### Requirement: Live capabilities surface

The nodes UI SHALL show each node's live capabilities (engines, transcode
formats, storage, platform) as chips fed by the health payload, marking them
as auto-detected; a node whose capabilities degrade SHALL render degraded
rather than disappear.

#### Scenario: Engine probe fails after enrollment

- **WHEN** a node's engine probe stops loading models
- **THEN** the node shows its remaining capabilities and a degraded state
