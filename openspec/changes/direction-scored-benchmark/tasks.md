# Tasks

## 1. Gold fixtures

- [x] 1.1 Create 2–3 chapter fixtures (Ukrainian literary dialogue: explicit tags, pronoun turns, unattributed turns, collective characters) with gold speakers/emotions.
- [x] 1.2 Verify every label against ukrainian-word-stress / grammar references; document sources in the fixture files.

## 2. Scorer

- [x] 2.1 Implement `src/benchmarks/score_direction.py` (pure scoring function + CLI) with the four metrics.
- [x] 2.2 Unit tests: perfect plan, swapped speakers, split cast, wrong-gender mapping, missing labels.

## 3. CLI benchmark and evidence

- [x] 3.1 Extend the benchmark runner to execute N configs over fixtures and write `results/direction-benchmark/runs/*.json`.
- [ ] 3.2 Produce a baseline report for rules vs mistral (if key configured) and commit it as evidence.

## 4. Compare UI scoring and promotion

- [x] 4.1 Bot: compare endpoint accepts fixture selection and returns per-run scores; promotion endpoint stores book/global default.
- [x] 4.2 `studio_production` default provider/model columns + resolution order (book > env > built-in).
- [x] 4.3 Studio UI: fixture selector, score column, Promote action; Rust tests.

## 5. Verify, deploy, archive

- [ ] 5.1 Full check battery; deploy bot (Jetson) — no worker image change expected.
- [ ] 5.2 Update docs (benchmarking rule page + audiobook-studio); archive this change.
