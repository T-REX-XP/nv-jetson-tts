# Tasks

## 1. Backend: pipeline status

- [x] 1.1 `GET /api/studio/projects/{id}/pipeline` in bot/src/studio.rs: returns `{steps: [{id, title, status: done|current|blocked, hint}]}` computed from DB state — chapters present; cast table non-empty; every cast character has engine+voice assigned; direction run for the project; review queue empty/approved; sound design optional (always passable); render step current when previous done. 404 unknown project.
- [x] 1.2 Tests: fresh project (step 1 done, step 2 current); project with cast but unmapped voices (step 3 blocked with hint); fully mapped + directed + approved (step 7 current); unknown project 404.

## 2. Frontend: stepper shell

- [x] 2.1 studio.html/studio.js: replace the tab bar with a stepper header (7 steps, status icons, click-to-revisit done steps) + Back/Next footer buttons; step bodies reuse the existing tab screens (Script & clips → step 1, Character voices cast table → step 2, voice mapping → step 3, direction → step 4, review → step 5, Sound design → step 6, Export/render → step 7).
- [x] 2.2 Gating: fetch the pipeline endpoint on project load and after every mutating action; Next disabled on blocked steps with the server hint shown; done steps clickable; current step highlighted.
- [x] 2.3 Render relocation: Render chapter / render-all buttons render only in step 7; remove them from the clip list (step 1). Per-clip play buttons stay (auditioning is not rendering).
- [x] 2.4 Preserve existing behavior inside step bodies: prosody toolbar (step 1), cast extraction providers, voice selects with gender prefixes, ignore-filtered engine lists, posters.

## 3. Wrap-up

- [x] 3.1 Battery: cargo fmt/clippy/test (bot/), node --check, both-way id audit, zero inline styles (CSP), doc links. — Green on the implementation tree: 97 cargo tests, fmt/clippy clean, node --check OK, id audit clean, 0 inline styles, 310 doc links OK.
- [x] 3.2 Commit + push (main session), Jetson rebuild, live verify (walk all 7 steps on the re-imported Хороша сестра project: gates block correctly, cast extraction enables step 3, render buttons only in step 7), archive. — FULL 7-step walkthrough executed via API on Хороша сестра (90f83899…), all gates verified live, evidence in results/studio-walkthrough/ (voice-mapping.json, speakers-dump.json, cleanup-report.json, direction-log.json, walkthrough-final.json, walkthrough-complete.json, export-retry.json). Walkthrough: (1) mapped Narrator + all 10 cast characters to RTF-probed fast engines (gate 3 passed); (2) reset 2859 cancelled + 34 completed leftover clips to draft after DB backup (Direct requires draft clips); (3) Direct via mistral cloud, ready in ~6 min — plan had 104 speakers, cleaned to 28 (78 garbage labels merged to Narrator, 6 alias merges, 16 real extra characters kept with valid voices; fixed clips stranded on mova/piper/fish engines); (4) review queue 131 pending → 0 (38 confirmed, 93 corrected); (5) rendered all 3017 clips in ~1.5 h (3009 done first pass; 8 digit-containing Holos clips failed on missing num2words in the CM5 container — hotfixed + pinned in requirements/worker.txt 05a779b, retry completed 3017/3017); (6) export initially failed on missing book_production capability — deployed Audiobooker + book-assets into the worker CWD mount and hotfixed pedalboard + libatomic1 (pinned 5bd1a36); (7) export_state=ready after ~29 min mix; exported M4B verified: HTTP 206, 262,196,695 bytes, audio/mp4; pipeline all 7 steps done; fish reloaded and available on CM5.
