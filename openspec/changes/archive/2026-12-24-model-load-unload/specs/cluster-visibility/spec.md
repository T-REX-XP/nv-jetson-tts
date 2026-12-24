# cluster-visibility Delta

## ADDED Requirements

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
