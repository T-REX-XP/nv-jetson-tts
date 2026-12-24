# voice-lab Specification

## Purpose

TBD - created by archiving change voice-lab-ui-consistency. Update Purpose after archive.

## Requirements

### Requirement: Device-to-model A/B comparison

The admin Voice lab SHALL let the operator enter a text sample and select two
devices from the enrolled TTS-capable nodes with a model (advertised engine)
per device, render the same text through the normal job pipeline once per
side, and play both results side by side with per-side wall time. Devices
with different models compare models across devices; selecting the same model
on two devices compares the devices. A device pinned per side filters that
side's models to the node's advertised engines; "Any device" keeps
auto-routing.

#### Scenario: Compare Supertonic on the CM5 with lilTTS on the Jetson

- **WHEN** the operator picks Device A = orange-pi-cm5 with model
  `supertonic-cm5-v3` and Device B = Jetson Nano with `liltts-gpu`, enters a
  sample and renders both sides
- **THEN** two jobs are created with the chosen engines, both complete, and
  each side offers playback of its audio with its wall time

#### Scenario: Ineligible engine fails honestly

- **WHEN** the chosen model has no eligible node at render time
- **THEN** that side's job fails and the lab shows the failure on that side
  without affecting the other side

#### Scenario: Re-render cancels the previous job

- **WHEN** the operator re-renders a side that already has a queued or
  running job
- **THEN** the previous job is cancelled best-effort so the queue is not
  littered
