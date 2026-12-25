# Tasks

## 1. Stress chain into lilTTS — DONE

- [x] 1.1 `bot/tts_worker.py`: run `UkrainianFrontEnd.from_env()` (verbalizer + neural + dictionary) over the text before `phonemize()` for liltts engines; author marks preserved; dictionary remains the fallback.
- [x] 1.2 Same wiring in the CM5 worker path (`src/cluster/cm5_worker.py`) if it phonemizes liltts text itself. — N/A: CM5 hosts no liltts engine and never phonemizes liltts text (verified); only the inter-part pause helper is shared.
- [x] 1.3 Node env: `TTS_STRESS_NEURAL=1` for liltts nodes (deploy configs + docs); deployment checks: `num2words` importable in the Jetson bridge env, `LILTTS_AUTO_STRESS` != 0. — Live on Jetson: env set, lilstressor-uk model (sha256-verified) + package installed, num2words 0.5.14 importable, LILTTS_AUTO_STRESS unset (defaults on per text.py:113). Docs wording folded into 4.1.
- [x] 1.4 Tests: heteronym sentence gets the neural reading (not first-reading); author-marked text passes through unchanged; out-of-dictionary content words receive marks. — 50 new tests, 322 total OK.

## 2. Reference utterance layer — DONE

- [x] 2.1 Replace `split_text`/regex sentence splitting in `bot/tts_worker.py` with the pinned reference `liltts.speak` layer (500-symbol cap, comma-aware cut, abbreviation/initial-aware `split_sentences`, `add_final_mark`, laughter joining); same for the CM5 worker. — Ported verbatim into `src/engines/liltts_utterance.py` (speak.py itself imports torch, absent from the bridge env); reference-parity tests included.
- [x] 2.2 Remove the 120 ms inter-part silence for liltts (both workers); optional configurable sentence-boundary pause, default none. — `part_pause_ms()`: 0 for liltts-*, 120 others, `TTS_PART_PAUSE_MS` override.
- [x] 2.3 Whole-clip peak limit + TooManyFrames re-cut (reference semantics).
- [x] 2.4 Tests: 3-sentence prose -> 3 parts (not 4); "Див. проф. Іванова у вул. Хрещатик, 5." -> 2 sentences; no inserted silence samples between parts; final mark added to unpunctuated tails.

## 3. Evidence

- [x] 3.1 Before/after A/B: same sentences on Jetson (liltts-gpu) + CM5, ASR + stress accuracy via the existing harnesses; fragmentation counts before/after; results under results/quality-ukrainian/ (script-generated). — Jetson A/B done and committed as `results/liltts-quality/` (f7535fc): queue-rendered before/after WAVs for liltts-gpu + liltts-cpu, durations 12.987 -> 12.779 s (120 ms pauses removed), neural stress verified engaged on device (frontend output position-identical to raw lilstressor-uk). CM5 N/A (no liltts engine there). ASR harness not available on the Jetson — listening A/B recommended instead; noted in the README.
- [x] 3.2 Holos mark-convention A/B (U+00B4 vs U+0301) on the CM5 with ASR + listening notes; align call sites only after the evidence. — Done, with a correction: the first A/B sentence was degenerate (author marks coincided with engine defaults → byte-identical renders → false "marks ignored" alarm, since corrected in results/holos-mark-ab/README.md). In-container stage probe + corrected discriminating A/B (ab-report-2.json, holos2-*.wav): U+00B4 and U+0301 renders byte-identical to each other (sha 89f3f799…) and both differ from unmarked (sha 8ebea20c…) — author marks ARE preserved end-to-end on CM5 holos-rknn-acoustic (normalize keeps them, UkrainianFrontEnd applies them as occurrence-level overrides, ipa emits them). ASR/listening moot (machine comparison is exact). No call-site alignment needed; the Studio ´ button (U+0301) works on Holos as on liltts.
- [ ] 3.3 Studio clip-cap evaluation (symbol-aware vs 600 chars) with measured fragmentation before/after.

## 4. Wrap-up

- [ ] 4.1 Full battery + deploy (Jetson bridge env + CM5 worker image) + archive. — Jetson bridge deployed and verified live (handshake fix 1e82ea7 included); CM5 worker image sync (inert pause-default change) + docs + archive remain.
