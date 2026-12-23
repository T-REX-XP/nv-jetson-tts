# Proposal: fish-speech-uk engine (batch rendering on CM5)

## Why

Add `skypro1111/fish-speech-1.5-ukrainian` (Fish Speech 1.5 LoRA: 55 studio
speakers, 240 h varied Ukrainian intonation) as an optional audiobook engine.
It is the highest-quality open Ukrainian multi-speaker voice available, and
the user asked for it explicitly. License is CC BY-NC-SA 4.0 — **non
commercial**; acceptable for the owner's personal audiobook use, and must be
recorded in `docs/model-licenses.md`.

## Hardware acceleration reality (researched 2026-12-23)

- **Jetson Nano (classic, 4 GB)**: impossible. Fish Speech 1.5 needs
  PyTorch 2.x + CUDA 12-class stack; the Nano is frozen on JetPack 4.6 /
  CUDA 10.2 / torch ≤ 1.x, has 4 GB shared RAM and no Tensor Cores. Not a
  target, do not attempt.
- **Orange Pi CM5 (RK3588S)**: **no hardware acceleration exists for this
  architecture** — the 6 TOPS NPU has no RKNN port for dual-AR transformer
  TTS (same situation as mova-tts/OmniVoice), and no llama.cpp/GGUF path is
  confirmed for Fish Speech 1.5's dual-AR backbone (community conversions
  fail on `architectures`; only the newer S2-Pro Qwen3-based model is
  supported upstream). What remains is **CPU inference (4× Cortex-A76)**
  via PyTorch — slow (expected RTF ≫ 1) but viable for **overnight batch
  audiobook rendering**, which is exactly this cluster's use case.
- Honest conclusion: on current hardware this engine is a **batch/overnight
  CPU renderer on the CM5**, not a real-time engine. Real acceleration for
  this model requires a CUDA 12 GPU node (desktop or Orin) — out of scope
  here, noted as a future option.

## What changes

- New engine id `fish-speech-uk` (language uk, batch-oriented, disabled by
  default) registered in the worker + catalog, with a **feasibility spike
  first**: measure real RTF on the CM5 with the merged LoRA model before any
  integration is built. If measured RTF is worse than agreed threshold
  (> 20), the change stops with a documented negative result.
- Model preparation: download base + LoRA, merge (`merge_lora.py`), export
  weights for inference; document in `docs/model-preparation.md`.
- Isolated deployment: torch and fish-speech dependencies live in a **separate
  optional compose profile service** (`compose.fishspeech.yaml`), NOT in the
  main worker image — protects the image-size work; the worker calls it over
  HTTP like other engines.
- Catalog entry (55 voices is too many to curate; expose a curated subset of
  studio speakers with gender metadata for the casting system) +
  `docs/model-licenses.md` entry (CC BY-NC-SA 4.0, non-commercial note).
- Audiobook integration: engine appears in the studio engine list; long-form
  batch rendering with its queue slot isolated so slow jobs cannot starve
  interactive engines.

## Non-Goals

- No real-time/streaming use of fish-speech on the cluster.
- No NPU/GPU acceleration claims — none exist on current hardware.
- No voice cloning UI (the model is multi-speaker with fixed studio voices).
- No Jetson Nano support.

## Risks

- RTF on 4×A76 may be prohibitive (mitigation: the spike gates everything).
- torch CPU wheel size in the sidecar image (~+200 MB in its own image, main
  image unchanged).
- License is non-commercial — recorded, enforced by scope (personal use).
