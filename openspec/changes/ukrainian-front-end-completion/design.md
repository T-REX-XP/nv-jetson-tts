# Design

## Context

- The shared Ukrainian front-end is `src/engines/ukrainian_stress.py`
  (lilstressor-uk ONNX + dictionary fill + naholos + G2P), consumed by
  Supertonic (stress) and available to other engines; HolosTTS/mova-class
  phoneme models use ipa-uk separately.
- Model preparation follows `src/prepare/prepare.py` (pinned revisions +
  sha256, cache under `<repo>/.cache/models/`).
- Batch-lane sidecar pattern: defined in `fish-speech-uk-engine` (compose
  profile + own image + HTTP boundary + RTF gate). This change reuses it for
  mova-tts; whichever of the two gates first proves the pattern.

## Decisions

- **Verbalizer placement**: inside the front-end chain, BEFORE stress —
  verbalized words need stress marks ("1985" → "тисяча дев'ятсот вісімдесят
  п'ять" needs correct stresses). Sentence batching (the model is
  seq2seq, 12.69M params — fast); KV-cached ONNX FP32 per the model card.
  A per-sentence LRU cache bounds repeat cost on re-renders.
- **Safety**: the stage wraps everything in try/except → pass-through on any
  failure; `TTS_VERBALIZER=off` bypasses entirely; a golden-set benchmark
  (committed under `results/verbalizer/`) guards against regressions —
  numbers/dates/currency cases with expected verbalizations reviewed against
  ukrainian orthography rules.
- **mova-tts sidecar**: `deploy/mova.Dockerfile` + `compose.mova.yaml`
  (profile `mova`): llama.cpp built for aarch64 (the repo already ships
  llama.cpp know-how from the mova probe), model GGUF pinned + sha256 in
  prepare script, HTTP endpoint mirroring the fish-speech contract
  (`/health`, render endpoint returning WAV). Engine id `mova-tts`,
  `remote_engine()` semantics like other CM5 engines; batch lane, long
  timeout; studio visibility only when the sidecar is healthy.
  As built (task 2.2): the render endpoint returns the worker's own NDJSON
  event stream (base64 PCM16 chunks + done) instead of one monolithic WAV
  body — the coordinator kills worker streams with no data for 60 s, and
  per-section WAV responses would stall past that at measured RTFs; the
  worker's existing render handler then proxies the chunks unchanged.
  The runner is the prescribed mova-tts PyPI package (its HF-identical
  sampling), not raw llama-cli samplers.
- **Voices**: mova-tts ships narrator voices (and cloning refs); expose 2-3
  curated narrator voices (male/female) in the catalog; cloning out of scope.
- **Gate evidence**: `results/mova-tts/rtf-cm5.json` from a repo script;
  proceed/stop recorded like fish-speech.

## Risks / Trade-offs

- Two sidecar patterns (fish-speech + mova) landing together — share the
  compose/HTTP scaffolding shape so maintenance stays cheap.
- llama.cpp on 4×A76 for 0.7B Q8_0: plausible RTF 3-10 (token-bound TTS
  differs from chat; measured, not assumed — the gate decides).
