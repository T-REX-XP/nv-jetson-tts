# Tasks

## 1. Verbalizer stage

- [x] 1.1 `src/prepare/prepare.py`: pinned `lilnormalizer` download (revision + sha256, `TTS_LILNORMALIZER_DIR` override).
- [x] 1.2 `src/engines/ukrainian_stress.py`: verbalize → stress chaining, sentence batching + LRU cache, `TTS_VERBALIZER` auto|off, fail-open pass-through.
- [x] 1.3 Golden-set script + evidence under `results/verbalizer/` (before/after + latency); unit tests (cache, failure pass-through, off switch, chaining order).

## 2. mova-tts engine (gated)

- [x] 2.1 Spike on CM5: llama.cpp aarch64 + pinned GGUF, RTF harness over the reference paragraphs, `results/mova-tts/rtf-cm5.json`; proceed only at median RTF ≤ 20.
- [x] 2.2 `deploy/mova.Dockerfile` + `compose.mova.yaml` (profile `mova`): HTTP sidecar (/health, render → WAV), main image untouched.
- [x] 2.3 Worker client (batch lane) + engine registration + catalog narrator voices with genders; docs (model-preparation, engines, licenses).

## 3. Verify, deploy, archive

- [x] 3.1 Full check battery; deploy verbalizer (worker image via CI → CM5 + 148) and mova sidecar if gated in; verify a golden clip renders verbalized on-device. (Verbalizer deployed + verified in the CM5 container; mova sidecar verified live on-device and left opt-in — 4.8 GB RSS vs 8 GB RAM, see deploy/README.)
- [x] 3.2 Archive this change.
