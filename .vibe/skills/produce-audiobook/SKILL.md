---
name: produce-audiobook
description: Load when producing or changing the audiobook pipeline: book import, speaker/emotion direction (src/books/book_direction.py), Studio rendering, Audiobooker soundtrack mixing (src/books/book_production.py) and M4B export.
---

# Produce an audiobook

Docs: [docs/audiobook-studio.md](../../../docs/audiobook-studio.md),
[bot/README.md](../../../bot/README.md#audiobook-studio),
plan: [bot/AUDIOBOOK_STUDIO_PLAN.md](../../../bot/AUDIOBOOK_STUDIO_PLAN.md).

## Pipeline

1. **Import** — UABooks URL via the Book library, or EPUB/FB2/TXT/Markdown
   (≤ 16 MiB, ≤ 2M chars) into a Studio project.
2. **Direct book** — `src/books/book_direction.py` assigns speakers/emotions/
   voices with deterministic Ukrainian dialogue rules; the optional RKLLM
   Qwen2.5 1.5B on the CM5 proposes, the coordinator **verifies exact original
   text and clip order** before saving. Never let a model rewrite the text.
3. **Voices** — liltts CUDA (Siren/Boyd, expressive) for characters;
   Supertonic 3 NPU on the CM5 (M1–M5/F1–F5) for narration; Piper for fast
   CPU. Mark homographs with a combining acute (за́мок).
4. **Sound** — per-clip ambience/effects/offsets; mix rendered by the real
   Audiobooker mixer on the CM5 (`src/engines/audiobooker_adapter.py` +
   `src/books/book_production.py`); changing sound settings invalidates the export.
5. **Render & export** — clips/chapters/book through the shared persistent queue;
   **Export M4B** chapters with metadata.

## Standalone pieces

```bash
python src/books/book_production.py …                 # CM5 direction + mix
.venv/bin/python src/prepare/prepare_book_assets.py --out book-assets
python src/benchmarks/benchmark_audiobooker.py …      # demo scene/mixer test
python src/benchmarks/studio_benchmark.py …            # alternating-voice scene
```

## Direction providers

`src/books/cloud_direction.py` provides `rules` (deterministic baseline),
`worker` (CM5 RKLLM NPU) and `mistral` (cloud, `TTS_MISTRAL_API_KEY`, model
list from `/v1/models`) — each with a purpose. Direct **chapter by chapter**
(`chapters` scope) on large books: whole-book RKLLM runs time out (evidence:
`results/direction-benchmark/README.md`). Compare providers without saving via
`POST /api/studio/projects/{id}/direction/compare`; benchmark with
`src/benchmarks/benchmark_direction.py`.

## Evidence and rules

- Full-book runs are evidenced in `results/full-book*/` (68 clips) and
  `results/cm5/`; link them, don't re-claim numbers.
- `tests/test_book_direction.py` must pass (`PYTHONPATH=. python -m unittest discover -s tests`).
- Voice/model licenses apply to distributed audio — docs/model-licenses.md.
