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
