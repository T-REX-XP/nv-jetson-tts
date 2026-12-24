# lilTTS quality fix - Jetson bridge A/B (script-generated)

Fixture (identical before/after, 171 chars):

> Замок стоїть на високій горі над містом. Я зачиню замо́к ключем і перевірю всі вікна. У 2026 році кобур лежав на столі біля вікна, і ніхто не згадував про нього в розмові.

Before = production code at a3c8f06 (150-symbol split, 120 ms inter-part silence,
dictionary-only stress). After = quality fix (reference utterance layer, zero inter-part
pause for liltts, neural stress TTS_STRESS_NEURAL=1 via lilstressor-uk) at 1e82ea7.
Both rendered through the production queue (POST /api/jobs) on the Jetson Nano coordinator.

| phase | engine | state | parts | audio s | synthesis s | wall s | frames | wav s |
|---|---|---|---:|---:|---:|---:|---:|---:|
| before | liltts-gpu | completed | 3 | 12.987 | 2.53 | 2 | 311680 | 12.987 |
| before | liltts-cpu | completed | 3 | 12.987 | 10.69 | 11 | 311680 | 12.987 |
| after | liltts-gpu | completed | 3 | 12.779 | 2.39 | 9 | 306688 | 12.779 |
| after | liltts-cpu | completed | 3 | 12.779 | 9.95 | 10 | 306688 | 12.779 |

## Measured deltas

- Audio duration 12.987 s -> 12.779 s (-208 ms): the 120 ms inter-part silences are gone
  (3 parts -> 2 boundaries x 120 ms = 240 ms expected; residual +32 ms from stress-driven
  duration changes). Parts stay 3 for this fixture on both sides.
- liltts-cpu synthesis 10.69 s -> 9.95 s; liltts-gpu 2.53 s -> 2.39 s.
- Neural stress engaged on device: every content word receives a mark, including the
  out-of-dictionary 'кобур' (Кобуˈр); frontend output is position-identical to the raw
  lilstressor-uk model output for the same sentence (see ab-report.json neural_stress).
- Zero 'Neural stress unavailable' lines in the 30 min journal window after deploy.

## Deploy incident (fixed)

First deploy attempt failed every liltts job with 'Invalid worker handshake': the new
frontend diagnostics printed to stdout before the worker's ready line, and worker stdout
is the JSON protocol channel (bot/src/worker.rs pipes it line-by-line). Fixed in 1e82ea7
by routing all ukrainian_stress.py diagnostics to stderr; verified by clean restart +
successful renders.

## Not covered here

- ASR-based stress accuracy: no ASR harness on the Jetson; listening A/B recommended.
- CM5: hosts no liltts engine, so no CM5 A/B applies (cm5_worker pause default unchanged).
- Holos mark-convention A/B (U+00B4 vs U+0301) and studio clip-cap evaluation remain open
  in the change tasks.
