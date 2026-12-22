# Audiobook Studio

The web console's Studio turns books into chaptered M4B audiobooks. Full
feature documentation: [bot/README.md](../bot/README.md#audiobook-studio);
implementation plan: [bot/AUDIOBOOK_STUDIO_PLAN.md](../bot/AUDIOBOOK_STUDIO_PLAN.md).

## Workflow

1. **Book library** — paste a UABooks book/reader URL or browse the paginated
   catalog; the crawler downloads pages resumably, captures cover/metadata,
   and a local reader offers chapter navigation and adjustable typography.
2. **Create audiobook** — every chapter/paragraph becomes an editable Studio
   draft project (or import EPUB/FB2/TXT/Markdown directly, ≤ 16 MiB).
3. **Direct book** — detect Ukrainian speakers and emotions, assign a
   consistent engine/voice per character (RKLLM Qwen2.5 1.5B on the CM5 when
   installed, deterministic rules as fallback); the coordinator verifies the
   exact original text and clip order before saving.
4. **Sound design** — per-clip ambience, effects and offsets with gain/fades;
   the mix is rendered by the real Audiobooker mixer on the CM5. Saving new
   sound settings invalidates the export so the book can be remixed from the
   existing speech.
5. **Render & export** — render a clip, chapter or the whole book through the
   same persistent queue as Telegram; **Export M4B** produces a chaptered
   audiobook with metadata.

## Direction providers (speaker/emotion split)

**Direct book** analyzes speakers, emotions and scene cues. Large books must
be directed **chapter by chapter** (Scope selector) — sending a whole
5000+ clip book to the on-device RKLLM worker in one request times out (see
[results/direction-benchmark/README.md](../results/direction-benchmark/README.md)
for the diagnosis and measurements).

`GET /api/studio/direction/providers` lists the available providers, each with
its **purpose** and model catalogue:

| Provider | Purpose | Models |
| --- | --- | --- |
| `rules` | Deterministic Ukrainian rules baseline — free, offline, instant | — |
| `worker` | On-device Qwen2.5 1.5B on the RK3588 NPU via the CM5 — offline, private, slow on large books | qwen2.5-1.5b-rkllm |
| `mistral` | Cloud LLM via the Mistral API — strong quality, needs `TTS_MISTRAL_API_KEY` on the coordinator | live list from `/v1/models` (58+ chat models) |

- **Model choice**: pick any listed cloud model per run (e.g.
  `ministral-8b-latest` was 37× faster than `mistral-5-0-flash` on the same
  pages with equal speaker agreement — see the benchmark report).
- **Side-by-side compare**: `POST /api/studio/projects/{id}/direction/compare`
  with `{chapters?, runs: [{provider, model?}, ...]}` runs up to 4 providers on
  the same pages **without saving** and returns a per-clip speaker table
  (`side_by_side`) plus per-run stats. The Studio **Compare side by side**
  button uses it (rules is always the reference column).
- **Apply**: `POST /api/studio/projects/{id}/direct` with
  `{provider, model?, chapters?}` runs the chosen provider on the whole book or
  selected chapters and saves the plan (original text is verified unchanged).

Cloud/rules direction runs **on the coordinator** through
`src/books/cloud_direction.py` (subprocess with `TTS_PYTHON`), so it works even
when the CM5 worker is offline. Benchmarks:
`src/benchmarks/benchmark_direction.py`.

## Engines used for narration

- liltts CUDA (Siren/Boyd, 12 styles + neutral) for expressive principal
  characters — 9.39× real time on the Nano.
- Supertonic 3 NPU on the CM5 (ten Ukrainian voice profiles, lexical-stress
  dictionary; mark homographs explicitly with a combining acute, e.g.
  за́мок vs замо́к) for quality narration.
- Piper families for fast CPU work.

## Evidence

- Deployed on-device validation: [results/studio-nano/README.md](../results/studio-nano/README.md)
- Two-device CM5 production: [results/cm5/README.md](../results/cm5/README.md)
- Full-book production (68 clips): [results/full-book/README.md](../results/full-book/README.md),
  Supertonic variant: [results/full-book-supertonic/README.md](../results/full-book-supertonic/README.md)
- Voice comparison: [results/quality-ukrainian/README.md](../results/quality-ukrainian/README.md)

## Production scripts

`src/books/book_production.py` (direction + Audiobooker mix on the CM5) and
`src/books/book_direction.py` (deterministic speaker/emotion planning) are
driven by the Studio; the standalone demo scene lives in
`src/benchmarks/benchmark_audiobooker.py`.
