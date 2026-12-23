# Proposal: complete the Ukrainian front-end (verbalizer) + mova-tts engine

## Why

History audit (user request): the earlier research asked to "add suggested
models and implement enhancements like naholos or stress dictionaries". The
stress half shipped (lilstressor-uk + dictionaries + naholos inside
`src/engines/ukrainian_stress.py`), but two recommended pieces were skipped:

1. **Verbalization** — numbers, dates, times, currencies and abbreviations in
   books are still synthesized digit-by-digit ("1985" is not read as
   "тисяча дев'ятсот вісімдесят п'ять"). `skypro1111/lilnormalizer-uk`
   (12.69M params, FP32 ONNX, Apache-2.0) fixes exactly this and runs in
   milliseconds on CPU.
2. **mova-tts** — the strongest open Ukrainian audiobook voice (0.7B
   neutts-air/Qwen fine-tune, ~1690 h of audiobook narration, built-in
   naholos + ipa-uk, GGUF Q8_0, Apache-2.0) exists only as a compatibility
   probe (`mova_nano_probe.py`, Jetson legacy-CUDA, "not production
   quality"). On the CM5 it can run as GGUF via llama.cpp on CPU — same
   batch-lane pattern as the gated fish-speech proposal.

## What changes

### Group 1 — verbalizer stage in the shared Ukrainian front-end

- New stage in `ukrainian_stress.py`'s chain: verbalize (lilnormalizer-uk
  ONNX, sentence-batched) → stress (existing chain) → engines. Order matters:
  verbalization first so stress sees words, not digits.
- Model prep: `src/prepare/prepare.py` gains `lilnormalizer` (pinned
  revision, sha256), env override `TTS_LILNORMALIZER_DIR` mirroring the
  lilstressor pattern.
- Opt-in/out: `TTS_VERBALIZER` = `auto` (default: on when the model is
  present) | `off`; a missing model degrades silently to today's behavior.
- Sentence-batched inference with a cache; failure of the stage must never
  fail synthesis (log + pass-through).
- Evidence: a repo script runs a golden set (Ukrainian numbers incl.
  ordinals/declension, dates, times, currency "₴", years, phone-like digit
  runs) through the chain and commits before/after text + RTF under
  `results/verbalizer/`.

### Group 2 — mova-tts GGUF engine on the CM5 (batch lane, gated)

- Engine `mova-tts` (uk, batch tier): GGUF Q8_0 via llama.cpp CPU on the
  CM5, wrapped as an HTTP sidecar (the fish-speech pattern: own compose
  profile + image, main worker image unchanged), worker client in the batch
  lane with long timeouts.
- **RTF gate first**: measure real RTF on the CM5 (fixed paragraph set, the
  same harness shape as fish-speech's spike); median RTF ≤ 20 proceeds,
  otherwise record the negative result and stop.
- Voice: the model ships narrator voices with zero-shot cloning; expose a
  curated default narrator voice set (no cloning UI in this change) and add
  catalog entries with gender metadata.
- Docs: model-preparation (GGUF download/pinned revision), engines page,
  licenses (Apache-2.0).

## Non-Goals

- No voice-cloning UI (fixed voices only).
- No OmniVoice / F5-TTS / Kokoro in this change (tracked for later; Kokoro
  only matters when an English book pipeline lands).
- No Jetson Nano support for mova-tts (4 GB + legacy CUDA).

## Risks

- Verbalizer errors can corrupt names/dates — mitigated by the golden-set
  benchmark, conservative pass-through of already-verbalized patterns, and
  the env kill-switch.
- mova-tts CPU RTF may exceed the gate (0.69 RTF was reported on a much
  faster 8-thread desktop CPU; the A76 cores are slower) — the gate exists
  precisely for this; overnight batch tolerates up to RTF 20.
