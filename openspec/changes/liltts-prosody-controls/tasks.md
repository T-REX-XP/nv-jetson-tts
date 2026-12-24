# Tasks

- [x] 0.1 Reference semantics extracted (sandbox-ref/gaps.md "Prosody controls", 2026-12-24): tag syntax, style_weights construction/normalization, style_strength mapping, speed range, stress-mark character, voice ids, example fixtures.
- [x] 1.1 Bridge: inline tag parsing + stripping before phonemize; per-span speed tensor driving (DONE 2026-12-24, Phase A commit cb1c781: parser port + word-anchored MARK insertion after the front-end + per-symbol speed feed on liltts-cpu; liltts-gpu raises a loud error). Prefs fields deferred to the emotion-mixer phase.
- [x] 1.2 Emotion mixer + strength through prefs → tensors (DONE 2026-12-24, Phase B: Prefs.emotion_mix/emotion_strength additive fields + jobs-table columns + validate rules + worker request plumbing + CPU style_weights/style_strength feed via liltts_utterance.emotion_feed; liltts-gpu rejected at validate and at the bridge). Global tempo slider UI deferred to the toolbar phase (speed already flows through prefs).
- [ ] 1.3 Studio clip inspector prosody toolbar (´ stress at cursor, speed tag for selection, emotion mixer UI); Voice lab mixer sliders.
- [ ] 1.4 Example presets as test fixtures (homographs, laughter, numbers).
- [ ] 1.5 Tests + A/B audio evidence vs the reference sandbox output for the same tagged text.
- [ ] 1.6 Battery + deploy + archive.
