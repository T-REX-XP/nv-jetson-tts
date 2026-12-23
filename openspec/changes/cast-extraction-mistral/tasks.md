# Tasks

## 1. Extraction module

- [x] 1.1 Implement `src/books/cast_extraction.py`: chapter sampling + hash, provider prompt, strict JSON parser/normalizer, local fallback rows.
- [x] 1.2 Unit tests with a mock provider: valid output, malformed output fallback, alias normalization, sampling cap.

## 2. Storage and API

- [x] 2.1 Add `studio_cast` + `studio_cast_meta` tables; extract/Get/Put endpoints; stale flag from sample hash.
- [x] 2.2 Inject `input.cast` into direction inputs (local + worker paths); Rust tests.

## 3. Mapping integration

- [x] 3.1 `map_cast` consumes cast-table gender/age with precedence pin > cast table > local inference.
- [x] 3.2 Python tests: cast gender overrides local inference; pin still wins; unknown cast gender falls back to inference.

## 4. Studio UI

- [x] 4.1 Cast tab: table editor, extract/re-extract with provider picker, stale badge, confidence indicators.

## 5. Evidence, deploy, archive

- [x] 5.1 Run extraction on a real book sample; commit script-produced JSON under `results/cast-extraction/`.
- [ ] 5.2 Full check battery; deploy bot (Jetson) + worker image (CI → CM5); verify mapping uses cast gender on a re-run.
- [ ] 5.3 Update docs (privacy note + casting section); archive this change.
