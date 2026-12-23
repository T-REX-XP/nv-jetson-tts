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
   consistent engine/voice per character (gender-aware automatic casting via
   the voice registry, RKLLM Qwen2.5 1.5B on the CM5 when installed,
   deterministic rules as fallback); the coordinator verifies the exact
   original text and clip order before saving.
4. **Sound design** — per-clip ambience, effects and offsets with gain/fades;
   the mix is rendered by the real Audiobooker mixer on the CM5. Saving new
   sound settings invalidates the export so the book can be remixed from the
   existing speech.
5. **Render & export** — render a clip, chapter or the whole book through the
   same persistent queue as Telegram; **Export M4B** produces a chaptered
   audiobook with metadata.

## Clips, splitting and tags

Imported text becomes clips with a **sentence-aware splitter**: whole
sentences are packed up to 600 characters (a longer single sentence is
force-split at word boundaries and logged), a short trailing fragment
(< 120 chars) merges into the previous clip (up to +200 overage), and
dialogue lines starting with «—» stay whole with their speech tag. Speech
tags («— сказала Олена.») are **metadata, never synthesized**: a plan's tag
spans carry `method: "tag"`, are stored as `tag_text` on the spoken
segment's row, and render as a small annotation in the clip list. Each
source clip's original text is kept (`source_text`), so **re-runs read the
original, unsplit text** and keep their attribution anchors.

Playback: every rendered clip has an inline play button, and each chapter a
**Play** control that plays all rendered clips in order (single stream,
current clip highlighted).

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
- **Fixture scoring**: pick a gold fixture in the **Fixture** dropdown next to
  Compare — each successful run is then scored against the hand-verified labels
  (`speaker accuracy`, `cast consistency`, `gender mapping`, `emotion accuracy`)
  and the scores appear in the run summary. Fixtures live in
  `results/direction-benchmark/fixtures/`; the scorer is
  `src/benchmarks/score_direction.py`.
- **Promote**: each successful compare run has **Promote book** / **Promote
  global** buttons that store the config as the direction default. Resolution
  order for Direct book: explicit request → book default → global default →
  `TTS_DIRECTION_PROVIDER` env → built-in.
- **Apply**: `POST /api/studio/projects/{id}/direct` with
  `{provider, model?, chapters?}` runs the chosen provider on the whole book or
  selected chapters and saves the plan (original text is verified unchanged).

### Re-running direction (force)

Once a book is directed, the Studio shows a **Re-run (keep cast edits)**
checkbox next to the direction controls. With it checked, **Direct book**
re-runs the chosen provider on the whole book (`force: true`):

- Manual per-speaker cast edits (engine/voice/speed) are stored as overrides
  (`studio_cast_overrides`) and re-applied after every re-run — they win over
  automatic mapping and travel to worker nodes inside the direction input.
- Only clips whose speaker, voice or text changed lose their rendered audio;
  unchanged clips keep it, and the export is invalidated only when something
  actually changed.
- Re-run is refused while render jobs are active; pins whose engine is offline
  keep the plan voice and are flagged in the direction summary
  (`production.cast_warnings`).
- Without the checkbox, whole-book re-run on a directed book is still refused
  (HTTP 409); chapter-scoped direction works as before.

Segment ids are regenerated on every re-run — integrations must track clips by
`(chapter_id, ordinal)` or source clip id, never by segment id.

Cloud/rules direction runs **on the coordinator** through
`src/books/cloud_direction.py` (subprocess with `TTS_PYTHON`), so it works even
when the CM5 worker is offline. Benchmarks:
`src/benchmarks/benchmark_direction.py`.

## Attribution confidence and review queue

Every spoken clip carries an attribution **method** and **confidence**:
`anchor` 0.95 (explicit speech-tag attribution), `model-cast` 0.9 (model
answer matched the cast table), `model` 0.7, `rules-cue` 0.4 (name near a
speech verb / turn-taking with distinct identified neighbours), `unknown` 0.0.
There is **no blind inheritance**: a clip never silently inherits the previous
speaker; weak evidence lands in the **review queue** instead
(`TTS_ATTRIBUTION_REVIEW_THRESHOLD`, default 0.5 — clips below it are queued).

The model pass runs **once per chapter** (split only when the prompt exceeds
~12k characters) and receives the cast list (canonical names + aliases), the
dialogue with its tags, and the previous two resolved speaker turns; it is
instructed to answer `unknown` rather than invent names. Measured on the gold
fixtures ([results/direction-benchmark/runs/](../results/direction-benchmark/runs/)):
mistral average speaker accuracy 0.926 → 1.0 with the cast-aware batching;
rules 0.915 → 0.868 — the removed inheritance turns silent guesses into
honest review items.

**Review queue** (`GET /api/studio/projects/{id}/review`, Studio → cast tab →
Review queue): each entry shows the clip excerpt, suggested speaker, method
and confidence. **Confirm** accepts the suggestion; **Correct** assigns the
right speaker (suggestions from the cast table). Corrections are keyed by
`(chapter_id, source_id)` — stable across re-runs — and are re-applied to the
plan before segments are written, so a corrected attribution survives every
future re-run. Clips show `review`/`corrected` badges in the clip list.

## Automatic casting (voice registry)

Direction used to assign character voices round-robin, ignoring gender — a
female character could receive a male bass. Casting now runs through
`src/books/voice_registry.py` and the curated catalog
`src/books/voices.catalog.json` (46 voices across 13 engines), which is the
single source of truth shared with the Rust admin console.

**Catalog fields** per voice: `engine`, `voice`, `gender` (male/female),
`age`, `timbre`, `language` (uk/en), `tier` (3 = flagship/expressive,
2 = standard, 1 = basic), `backend`, `source` (upstream-verified,
parsed-from-name, or curated). Keep engine ids in sync with
`bot/src/model.rs` `ENGINES` when adding engines.

**Gender inference** (highest confidence first): admin override → patronymic
suffix (-ович/-івна) → name lexicon → past-tense verb agreement in the
character's speech tags (сказав/сказала) → pronoun (він/вона, only with a
speech verb) → name-ending heuristic (low confidence, soft preference only).
Confidence ≥ 60 hard-filters voices by gender; conflicting signals are flagged
(`gender_conflict`) in the plan's `cast` output for admin review.

**Mapping**: hard constraints are the live cluster engine inventory (passed as
`engines` in the direction input), book language, and confident gender; soft
scores prefer higher tiers for prominent characters, unused voices
(distinctness), and gender match for low-confidence cases. One voice per
character; the narrator keeps its legacy default (Supertonic M1, else liltts
Siren) unless pinned. Manual pins always win.

**Cast table (character metadata)**: each project has a book-level cast table
(`GET/PUT /api/studio/projects/{id}/cast`, edited in the Studio "Cast table"
section): name, aliases, gender, age, prominence, description, sample quote,
confidence and source. **Extract** fills it from the book sample (first
chapter + up to 2 dialogue-dense chapters, 24 000-character cap) via
`POST .../cast/extract` with a provider picker — `mistral` (cloud LLM) or
`rules` (local heuristics, always available). The book changes after an
extraction → the API flags the table `stale` (sample-hash comparison) and the
UI shows a badge; edit-wins: manual rows keep `source: manual` and survive
re-extraction review. Mapping consumes the table with precedence
manual pin > cast-table gender/age > local inference — cast gender
(confidence 90) hard-filters voices like a confident inference, age biases
the timbre choice.

**Cloud privacy**: extraction with `mistral` sends the sampled text
(≤24k characters of book text) to the Mistral cloud API — it never happens
automatically: extraction runs only when the admin presses Extract, and
`rules` keeps everything local. The Mistral key lives in the coordinator
env (`TTS_MISTRAL_API_KEY`, git-ignored); without it the mistral option is
rejected and the local fallback still works.

**Admin tuning — Casting tab (preferred)**: the Studio "Casting" tab edits a
saved casting document (weights, per-speaker pins, narrator pin) via
`GET`/`PUT /api/studio/casting`; the bot validates pins against the embedded
catalog (unknown engine/voice pair → 400) and injects the document into every
direction run — coordinator-local and worker alike — so changes apply to the
next run **without a restart**. The tab also renders the gender-evidence list
from recent plans (per character: inferred gender, method, confidence, and a
conflict badge). Env vars below remain the headless/break-glass path; saved
config wins over env, env wins over built-in defaults.

| Variable | Meaning |
| --- | --- |
| `TTS_CAST_OVERRIDES` | JSON string **or path to a JSON file**: `{"narrator": {"engine": ..., "voice": ..., "gender": ...}, "characters": {"Ім'я": {"gender": "male", "engine": ..., "voice": ...}}}` |
| `TTS_NARRATOR_VOICE` | `engine:voice` pin for the narrator |
| `TTS_BOOK_LANGUAGE` | book language when the input does not say (`uk`) |
| `TTS_VOICE_MAP_W_TIER` | quality-tier weight (default 2.0) |
| `TTS_VOICE_MAP_W_DISTINCT` | fresh-voice-per-character weight (default 3.0) |
| `TTS_VOICE_MAP_W_GENDER` | soft gender-match weight (default 1.5) |

`GET /api/studio/voices` returns the catalog plus the active weights, override
location and coordinator engine list. File-based overrides survive
re-direction; per-run pins sent in the direction request
(`input.casting.overrides`) rank above the saved document, and manual
per-speaker edits via `POST /api/studio/projects/{id}/cast` are re-applied
after re-runs (see [Re-running direction](#re-running-direction-force)).

Evidence: [results/voice-mapping/cast-mapping.json](../results/voice-mapping/cast-mapping.json)
— on the same fixture, legacy round-robin mismatched 2 (CM5) / 1 (Jetson)
character genders; registry casting mismatched 0 with distinct voices.
Reproduce with `python src/benchmarks/benchmark_voice_mapping.py`.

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
- Automatic casting benchmark: [results/voice-mapping/cast-mapping.json](../results/voice-mapping/cast-mapping.json)

## Production scripts

`src/books/book_production.py` (direction + Audiobooker mix on the CM5) and
`src/books/book_direction.py` (deterministic speaker/emotion planning) are
driven by the Studio; the standalone demo scene lives in
`src/benchmarks/benchmark_audiobooker.py`.
