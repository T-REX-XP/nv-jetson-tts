# Tasks

## 1. Stress chain into lilTTS

- [ ] 1.1 `bot/tts_worker.py`: run `UkrainianFrontEnd.from_env()` (verbalizer + neural + dictionary) over the text before `phonemize()` for liltts engines; author marks preserved; dictionary remains the fallback.
- [ ] 1.2 Same wiring in the CM5 worker path (`src/cluster/cm5_worker.py`) if it phonemizes liltts text itself.
- [ ] 1.3 Node env: `TTS_STRESS_NEURAL=1` for liltts nodes (deploy configs + docs); deployment checks: `num2words` importable in the Jetson bridge env, `LILTTS_AUTO_STRESS` != 0.
- [ ] 1.4 Tests: heteronym sentence gets the neural reading (not first-reading); author-marked text passes through unchanged; out-of-dictionary content words receive marks.

## 2. Reference utterance layer

- [ ] 2.1 Replace `split_text`/regex sentence splitting in `bot/tts_worker.py` with the pinned reference `liltts.speak` layer (500-symbol cap, comma-aware cut, abbreviation/initial-aware `split_sentences`, `add_final_mark`, laughter joining); same for the CM5 worker.
- [ ] 2.2 Remove the 120 ms inter-part silence for liltts (both workers); optional configurable sentence-boundary pause, default none.
- [ ] 2.3 Whole-clip peak limit + TooManyFrames re-cut (reference semantics).
- [ ] 2.4 Tests: 3-sentence prose -> 3 parts (not 4); "Див. проф. Іванова у вул. Хрещатик, 5." -> 2 sentences; no inserted silence samples between parts; final mark added to unpunctuated tails.

## 3. Evidence

- [ ] 3.1 Before/after A/B: same sentences on Jetson (liltts-gpu) + CM5, ASR + stress accuracy via the existing harnesses; fragmentation counts before/after; results under results/quality-ukrainian/ (script-generated).
- [ ] 3.2 Holos mark-convention A/B (U+00B4 vs U+0301) on the CM5 with ASR + listening notes; align call sites only after the evidence.
- [ ] 3.3 Studio clip-cap evaluation (symbol-aware vs 600 chars) with measured fragmentation before/after.

## 4. Wrap-up

- [ ] 4.1 Full battery + deploy (Jetson bridge env + CM5 worker image) + archive.
