# Direction provider benchmark — narrator/speaker split

Diagnosis and measurements for the "everything stays Narrator" report on large
Studio books (e.g. the 5775-clip war novel prologue).

## Root cause (live system, 2026-12-22)

The direction engine itself was never broken — `src/books/book_direction.py`
detects «— Джозі! — сказав Філіп.» → **Філіп** correctly (see
`war-prologue/side-by-side-mistral.json`). The failure was in delivery:

- **Direct book** sent the *entire* book (5775 clips) in one HTTP request to
  the CM5 worker (`POST /direct-book`), which ran RKLLM inference over every
  dialogue group sequentially.
- Live coordinator DB (`studio_production`): the 5775-clip project failed with
  `500 Book direction failed`; the CM5 journal shows the direction subprocess
  **timed out** (21:13) and **died with a signal** (22:41). A 5184-clip project
  failed with "Analysis interrupted by restart".
- Small books (68 clips) completed fine — which is why the feature looked
  "completely broken" only on large imports.

Fixes shipped with this benchmark:

1. **Chapter/page scoping** — `POST /api/studio/projects/{id}/direct` now
   accepts `{provider, model, chapters}`; direct one chapter at a time instead
   of the whole book.
2. **Provider choice with purpose** — `GET /api/studio/direction/providers`
   lists `rules` (deterministic baseline), `worker` (on-device RKLLM NPU) and
   `mistral` (cloud, model list from `/v1/models`), each with its purpose.
3. **Side-by-side compare** — `POST .../direction/compare` runs several
   providers on the same pages without saving and returns a per-clip
   speaker table (`side_by_side`).
4. Cloud providers run **on the coordinator** via
   `src/books/cloud_direction.py`, so direction no longer depends on the CM5.

## Measurements

Harness: `src/benchmarks/benchmark_direction.py` (rules vs cloud models on
identical pages; speaker agreement measured against the rules baseline).

| Fixture | Provider / model | Wall | Dialogue groups | Model groups | Infer errors | Speaker agreement vs rules |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| war-prologue (5 clips, the reported case) | rules | 0.003 s | 2 | — | 0 | — |
| war-prologue | mistral-5-0-flash | 5.5 s | 2 | 2 | 0 | 2/2 (100%) |
| fox-pages (16 clips, 2 pages of Фарбований Лис) | rules | 0.005 s | 6 | — | 0 | — |
| fox-pages | mistral-5-0-flash | 57.6 s | 6 | 3 | 1 | 6/6 (100%) |
| fox-pages | ministral-8b-latest | **1.5 s** | 6 | 6 | 0 | 6/6 (100%) |

Raw data: `war-prologue/summary.json`, `fox-pages/summary.json`,
`fox-pages-ministral8b/summary.json` + per-clip `side-by-side-*.json`.

## Findings

- **Rules and cloud models agree 100%** on both fixtures — the deterministic
  Ukrainian rules are a strong baseline; cloud models add value on ambiguous
  dialogue without attribution verbs.
- **Model choice matters**: the reasoning model `mistral-5-0-flash` took 57.6 s
  for 2 pages (and returned content as thinking+text parts, now handled);
  `ministral-8b-latest` did the same job in 1.5 s with all 6 groups
  model-answered. Reasoning models also reject an explicit `temperature`
  (handled: omitted unless `TTS_MISTRAL_TEMPERATURE` is set).
- End-to-end verified against a locally running coordinator: providers list,
  compare (rules vs ministral-8b, agreement on every dialogue clip) and a
  scoped `direct` that changed segment speakers from all-Narrator to
  `{Narrator: 5, Філіп: 1, Джозі: 1}`.

## Reproduce

```bash
set -a; . ./.env.mistral; set +a   # TTS_MISTRAL_API_KEY (git-ignored)
PYTHONPATH=. python src/benchmarks/benchmark_direction.py \
  --text results/direction-benchmark/fixtures/war-prologue.txt --pages 1 \
  --paragraphs-per-page 5 --providers rules,mistral \
  --output results/direction-benchmark/war-prologue
PYTHONPATH=. python src/benchmarks/benchmark_direction.py \
  --text results/full-book/source.txt --pages 2 --paragraphs-per-page 8 \
  --providers rules,mistral --model ministral-8b-latest \
  --output results/direction-benchmark/fox-pages
```
