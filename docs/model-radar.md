# Model radar — edge TTS report analysis

Analysis of the community report *"Edge TTS for Bilingual Audiobooks —
Optimizing an Orange Pi CM5 and Jetson Nano Cluster"* against this repo's
stack, with measured evidence. Decisions: **adopted** (implemented and
benchmarked here), **deferred** (real fit, but the integration cost is a
separate project — evidence below), **skipped** (license or language support).

## Hardware reality (confirmed on our nodes)

- **Orange Pi CM5 (RK3588S)** — current toolchain, 6 TOPS NPU via RKNN Lite2,
  8 CPU cores. Runs the Ukrainian linguistic front-end and the larger
  quantized models. Confirmed: the neural stress tagger runs at
  **7.3 ms/sentence** (4 threads) inside the worker container
  ([evidence](../results/stress-benchmark/cm5/README.md)).
- **Jetson Nano (gen 1, 4 GB)** — frozen on JetPack 4.6 (Ubuntu 18.04, CUDA
  10.2). The bot venv runs Python 3.11, but the JetPack-era ONNX Runtime
  predates the `>=1.18` that lilstressor-uk requires, so the neural stress
  stage is CM5-only for now; the Jetson keeps its liltts dictionary stress.
  Lightweight C++/ONNX engines (Piper, liltts) remain the right fit there.

## Current stack audit (report vs reality)

| Report item | Status in this repo |
| --- | --- |
| Supertonic 3 upgrade | Already deployed: `supertonic-rknn-v3` (NPU) + `supertonic-cm5-v3` (CPU) on the CM5 |
| Piper / liltts / HolosTTS | Already deployed on both nodes (see [engines.md](engines.md)) |
| GrainSpeech too small for long-form | Agreed — kept as a low-latency native engine, not a narrator candidate |
| ipa-uk G2P | Already integrated (Holos pipeline, pinned commit in `requirements/worker.txt`) |
| Dictionary stress | Already present: ukrainian-word-stress 2.1.0 (vendored for Supertonic) + liltts `stress.bin` lexicon (Holos/liltts) |
| Context-aware neural stress | **Adopted** — see below |
| Per-book stress dictionaries | **Adopted** — overrides file + occurrence-level author marks, see below |

## Adopted: Ukrainian stress front-end

New shared module `src/engines/ukrainian_stress.py` implements the report's
three-stage front-end for stress (verbalization stays with each engine's
existing normalizer):

```
author/override marks  →  neural (lilstressor-uk v17 ONNX, context-aware)
                       →  dictionary (ukrainian-word-stress / liltts lexicon)
                       →  optional naholos hybrid (offline, torch)
```

- **Occurrence-level author marks**: pre-marked words in book text keep their
  exact stress per occurrence (heteronyms like за́мок/замо́к can differ within
  one page) instead of being applied globally.
- **Per-book overrides**: `TTS_STRESS_OVERRIDES=/path/book-overrides.json`
  (`{word: marked-form}`), validated on load; the natural workflow is to
  collect low-confidence/missed words from the benchmark output.
- **Wired into** Supertonic (`supertonic_stress.py` now delegates to the
  shared chain) and Holos (`holos_accelerated.py`, mark adapted to U+00B4 for
  the IPA pipeline), env-gated via `TTS_STRESS_NEURAL=1`. Live on the CM5
  worker since 2026-12-23; all six engines verified healthy after enabling.
- **naholos** is supported as an optional offline provider
  (`TTS_STRESS_NAHOLOS=hybrid`) but not benchmarked here: it requires
  torch + transformers, which do not belong in the edge worker image.

### Measured evidence (repo scripts, `src/benchmarks/benchmark_stress.py`)

| Metric | dictionary (legacy) | neural | chain |
| --- | --- | --- | --- |
| Heteronym accuracy (34 gold-marked words, 10 sentences) | 52.9 % | **97.1 %** | **97.1 %** |
| Coverage on book prose (war-prologue) | 72.1 % | 82.0 % | 82.0 % |
| Latency, desktop (4 threads) | 0.07 ms/sent | 3.75 ms/sent | 3.91 ms/sent |
| Latency, CM5 container (4 threads) | 0.11 ms/sent | 7.29 ms/sent | 7.31 ms/sent |

Evidence: [windows](../results/stress-benchmark/windows/README.md) ·
[cm5](../results/stress-benchmark/cm5/README.md) ·
[fixtures](../results/stress-benchmark/fixtures/README.md).

Findings worth knowing:

- The neural tagger disambiguates heteronyms from context (за́мку/замку́,
  за́мок/замо́к, му́ку/мука́, а́тлас/атла́су, ві́кна/вікна́ all correct); its single
  miss (виси́в read as ви́сів) is a prime per-book override candidate.
- The legacy dictionary skips ambiguous words entirely (16 of 34 gold words
  unmarked) and can emit **double marks** (до́гові́р) — the artifact the
  lilstressor author warns about.
- Gold labels were verified against the ukrainian-word-stress dictionary and
  slovnyk.ua after the first benchmark round caught four of our own labeling
  errors (нови́й, бі́ля, буди́нку, две́рях) — the models were right.

## Deferred (real fit, separate integration project)

| Model | Why deferred (measured/probed) |
| --- | --- |
| Kokoro-82M (English) | G2P stack `misaki[en]` pulls **spacy + spacy-curated-transformers + phonemizer + num2words** (PyPI metadata probed 2026-12-23) — too heavy for the edge worker image. The report's RK3588 validated path is the prebuilt sherpa-onnx/rkvoice-stream C++ binary, which is its own integration project. `piper-english` covers basic English today. |
| robinhad/ukrainian-tts | Probed repo: an ESPnet **training** framework (app.py, training/, config.yaml), no ready ONNX runtime package; needs espnet_onnx + model export. |
| Mikhailo/mova-tts | Probed HF repo: GGUF Q4_K_M/Q8_0 + chat_template — a neutts-air-style speech LM needing its audio-codec runtime on CPU; no RKNN port (report agrees). 0.7B on CM5 CPU is plausible but the runtime integration is a project. |
| OmniVoice + omnivoice-lora-uk | Diffusion LM backbone; report itself notes the RKNN port request is still open. |
| Oriado08/ukrainian-f5-tts-multi | F5-TTS runtime (vocoder + aligner) is desktop-class; batch/overnight CPU only. |
| lilnormalizer-uk (verbalization) | 3-ONNX KV-cached seq2seq (encoder/decoder_step/spans) — feasible on the CM5 but a separate stage; today liltts `ukrainian.normalize` covers basic normalization on the Holos path. Next frontend increment after overrides workflow. |
| stressifier-byt5-g2p, ukrainian-accentor, ukrainian-word-stress+Stanza | Heavier or legacy alternatives for the same stress stage; lilstressor-uk (90.9 MB ONNX, 8.6 ms/sent reference) wins on edge fit. |
| Pocket TTS / Chatterbox Nano / Matcha+Vocos (English) | Re-evaluate if bilingual English demand grows; no Ukrainian, and piper-english covers the current need. |

## Skipped (license or language support)

- **fish-speech-1.5-ukrainian** — CC BY-NC-SA 4.0 (non-commercial) conflicts
  with this repo's MIT license.
- **XTTS-v2, Chatterbox Multilingual V3, CosyVoice 3, Qwen3-TTS** — no
  official Ukrainian support; the report warns XTTS-v2 drifts into Russian
  phonetics on Slavic tags.
- **VoxCPM2** — 2B parameters, poor edge fit; vendor-table Ukrainian WER
  (5.85 %) is worse than Supertonic 3 (1.23 %).

## Recommended next steps (value order)

1. **Per-book overrides workflow**: surface the benchmark's low-confidence and
   missed words in the Studio direction panel; write `book-overrides.json`
   next to each book and point `TTS_STRESS_OVERRIDES` at it.
2. **lilnormalizer-uk verbalization** stage before stress (numbers, dates,
   currencies) — the remaining piece of the report's three-stage front-end.
3. **naholos hybrid offline pass** for literary books where narrator-grade
   stress matters more than latency (torch is fine off-device).
4. **Kokoro-82M via the sherpa-onnx C++ binary** for English narration if
   bilingual books become a real workload.
5. **Jetson neural stress**: re-check the venv's ONNX Runtime version; if
   >=1.18 can be installed alongside the JetPack stack, the same
   `TTS_STRESS_NEURAL=1` switch works there (Python 3.11 already satisfies
   lilstressor's >=3.10).
