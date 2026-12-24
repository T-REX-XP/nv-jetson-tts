# Proposal: fish-speech-1.5-ukrainian batch engine

## Why

The user ordered fish-speech-1.5-ukrainian added as an engine. The feasibility
spike (archived 2026-12-24) measured **median RTF 44.04** on the CM5 and
stopped at the ≤ 20 gate; the user explicitly overrides that decision — the
engine ships as a **batch-lane sidecar** with the measured numbers recorded.
Honest expectation: a 5-minute chapter renders in roughly 3.5–4 hours on the
CM5; book-scale rendering is impractical on this hardware, per-clip and
chapter experiments are supported.

## What changes

- **CM5 environment** (the spike artifacts were removed per the STOP rule —
  reinstall, scripted): venv `~/fish-venv` (torch CPU + fish-speech inference
  deps), the model (skypro1111/fish-speech-1.5-ukrainian ships **full merged
  weights** — 1.28 GB model.pth + 188 MB VQGAN, sha256-pinned), and the
  upstream fish-speech v1.5.0 checkout providing the inference modules.
- **Sidecar** `src/cluster/fishspeech_sidecar.py` (mirrors mova_sidecar.py):
  `/health` + streaming `/render` (the worker's NDJSON PCM protocol at
  44100 Hz), single slot, bearer token; voice cloning via a bundled reference
  wav (random timbre is unreliable for this LoRA — recorded in the spike).
- **Worker client** `src/cluster/fishspeech_client.py` (mirrors
  mova_client.py, 44100 rate); registered in cm5_worker's Runtime behind the
  sidecar health probe (`TTS_FISH_SIDECAR_URL`/`TTS_FISH_TOKEN`).
- **Engine** `fish-speech-uk` in `bot/src/model.rs` (uk, batch, styles
  [neutral], speeds [1.0], backend "RK3588 CPU (fish-speech)", stream_rate
  44100) + catalog voice(s) from the reference audio.
- **Load/unload integration**: the control helper gains the fish-speech unit
  (engine → unit mapping), so the engines page Load/Unload covers it.
- **Spec**: the `fish-speech-engine` gate requirement is amended — the ≤ 20
  gate is overridden by the 2026-12-24 user decision; the engine is
  batch-only with measured RTF recorded, never the default.

## Capabilities

- `fish-speech-engine`: modified (gate overridden by explicit user decision;
  engine exposed as batch sidecar).
- `voice-lab`: the new engine appears in the lab's device→model lists like
  any other.

## Impact

CM5 disk −3.5 GB (venv + weights + checkout); sidecar RAM ~4–6 GB while
loaded (unload via the engines page when idle); CI image + Jetson bot
rebuild; CM5 + 148 redeploy.
