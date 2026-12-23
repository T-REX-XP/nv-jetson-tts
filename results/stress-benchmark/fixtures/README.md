# Stress benchmark fixtures

- `heteronyms.json` — 10 gold-labeled sentences for heteronym accuracy.
  Cases 0–1 are the author examples from the
  [lilstressor-uk README](https://github.com/skypro1111/lilstressor-uk)
  (case 0 with an і→и orthography correction in "підійшли"); cases 2–9 are
  canonical Ukrainian heteronym pairs (за́мок/замо́к, му́ка/мука́, а́тлас/атла́с,
  ві́кна/вікна́) labeled by the repo author with standard literary stress.
  Stress marks are U+0301 combining acute after the stressed vowel.
- `war-prologue.txt` — excerpt from the user's book (same text as
  `results/direction-benchmark/fixtures/war-prologue.txt`), used for
  latency/coverage measurement on realistic prose.
