# Proposal: lilTTS utterance quality (reference-parity fixes)

## Why

A gap analysis against the reference sandbox (tts.skravchenko.dev — the
lilTTS author's own site) proved our model, config, stress dictionary and
front-end source are **byte-identical** to the reference. The user's
"stresses mostly wrong, speech sounds horrible" comes from the text→utterance
layer around that identical core (full evidence:
results-quality notes in the change design; analyst report preserved in the
session scratchpad `sandbox-ref/gaps.md`).

## What changes (evidence-ranked)

1. **Wire the stress chain into lilTTS** (the wrong-stress driver): run
   `UkrainianFrontEnd` (verbalizer + neural + dictionary) before `phonemize`
   in `bot/tts_worker.py` for liltts engines; enable `TTS_STRESS_NEURAL`
   (our own benchmark: heteronyms 97.1% neural vs 52.9% dictionary;
   dictionary-only coverage on real prose is 73.8% with content words
   unstressed). Author marks survive (verified).
2. **Reference utterance layer** (the choppiness driver): replace the local
   150-symbol word-boundary cutter + regex sentence split with the pinned
   reference `liltts.speak` layer (500-symbol cap = max_tokens−12,
   comma/semicolon/dash-aware cutting, abbreviation/initial-aware sentence
   splitting, `add_final_mark`, laughter joining) in `bot/tts_worker.py` and
   the CM5 worker.
3. **Remove the 120 ms inserted silence** between parts (reference inserts
   none); keep an optional, configurable sentence-boundary pause defaulting
   to the reference behavior (none) for liltts.
4. **Whole-clip peak limiting + TooManyFrames re-cut** (reference semantics)
   instead of per-part limiting.
5. **Deployment checks**: `num2words` present in the Jetson bridge env;
   `LILTTS_AUTO_STRESS` not `0`.
6. **Holos mark-convention A/B** (U+00B4 vs U+0301 through the real model,
   ASR + listening) — evidence task before any call-site change; the
   training convention is not publicly verifiable.
7. **Studio clip cap**: evaluate raising/symbol-aligning MAX_CLIP_CHARS so a
   clip maps to ~1 reference utterance (measured before/after).

## Out of scope

Engine tuning UI and book posters (separate change); fish-speech and
lilTTS-RKNN spikes (separate changes).

## Verification

A/B audio evidence: same sentences rendered before/after on the Jetson
(liltts-gpu) and CM5, ASR + stress-accuracy measurement against the existing
harnesses (results/stress-benchmark, results/quality-ukrainian patterns),
fragmentation counts (parts per text) before/after.
