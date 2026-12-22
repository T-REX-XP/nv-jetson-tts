# Jetson TTS Telegram bot

A Rust service for public Telegram access to the local Jetson Nano TTS engines. It includes a SQLite-backed persistent queue, a browser administration console and resident native CUDA inference for liltts.

## Features

- Send or forward plain text from a chat or channel, use `/read text`, or upload a UTF-8 `.txt` or `.md` document. Forwarded text uses the forwarding user's preferences and treats leading slash commands as text to read.
- Paste or forward a standalone public article URL, send an entire linked title, or enter `/url https://example.com/article`. The bot extracts the article title and readable body with [dom_smoothie](https://github.com/niklak/dom_smoothie), preferring explicit article-body markup and the Korrespondent article template when available. It then creates a normal synthesis job with the user's selected voice and format. The progress message starts at article extraction and the audio replies to the submitted link. Normal messages containing prose and links remain text inputs.
- Choose engine, voice, emotion, format and speed from `/settings` or `/start`.
- `/start` shows a Ukrainian overview of the bot's capabilities and current preferences. The **📖 Гайд** button and `/help` open the [Ukrainian guide](guide.uk.txt), including the currently configured usage limits.
- Use `/jobs` or `/queue` to view your own jobs, progress, retry a failed synthesis or cancel queued and active work.
- Each Telegram job has a formatted live status message with a text-weighted synthesis percentage, its position in the global processing queue, estimated time remaining, elapsed render time, and audio duration generated so far. The final status displays the actual audio length, synthesis time and speed relative to real-time playback. The message updates in place through synthesis, encoding and delivery, and survives service restarts.
- The Telegram typing indicator appears while a job is being synthesized, encoded or uploaded and refreshes about every four seconds until delivery finishes.
- Receive MP3 in the Telegram music player, Opus as a Telegram voice message, and WAV or M4B/AAC audiobook files as documents. Both the status and the finished audio reply to the submitted message, including forwarded text and uploaded documents. Audio captions include duration and generation time. If the original message was deleted, Telegram still sends the result. Large files are divided into uploadable parts when needed.
- Each Telegram user has independent preferences and job history. Public access is bounded by the queue and character limits, with explicit account blocking in the admin console.
- The admin console can inspect jobs, pause/resume the queue, cancel/retry and resend jobs, submit local test synthesis, download audio and manage user access.

Available engines include liltts CUDA and CPU (Siren and Boyd, 12 emotional styles plus neutral), HolosTTS CPU and CUDA, and the Piper voice families. The CM5 adds HolosTTS with an RK3588 acoustic network, Supertonic 3 with NPU and CPU modes, and native GrainSpeech on CPU. Engine changes preserve compatible preferences. liltts uses the Jetson-specific opset-16 and overlap-add graph when running on CUDA.

## Administration workspace

The web console uses a shared application shell, light and dark themes, responsive navigation and common controls. The coordinator serves these dedicated pages:

| Page | Purpose |
|---|---|
| [Overview](http://192.168.1.153:8098/) | Recent projects, synthesis activity and cluster health |
| [Synthesis jobs](http://192.168.1.153:8098/jobs) | Create jobs inline, search job history, inspect scripts, download, cancel and retry |
| [Book library](http://192.168.1.153:8098/books) | Browse and download books, read, edit details, archive or restore |
| [Audiobook Studio](http://192.168.1.153:8098/studio) | Manage projects and edit their clips, cast, soundtrack and export workspaces |
| [Voice lab](http://192.168.1.153:8098/sandbox) | Compare voice engines and live audio |
| [Sound lab](http://192.168.1.153:8098/sound-lab) | Audition and adjust a reference soundtrack mix |
| [Compute nodes](http://192.168.1.153:8098/nodes) | Hardware telemetry and independent node pause controls |
| [Users](http://192.168.1.153:8098/users) | Telegram account preferences and access controls |
| [Engines & limits](http://192.168.1.153:8098/engines) | Model capabilities and configured resource limits |

Book and audiobook project archives are reversible and retain their downloaded text and audio. Project editing and archiving are blocked during conflicting production work. Restoring an archived project makes the existing production assets available for editing and rendering again.

The [shared design system](../DESIGN.md) describes the shell, typography, theme tokens and responsive controls. The [live browser verification report](../results/ui-redesign/browser-verification.json) covers the phone and laptop layouts and the functional production workflows on both devices.

## Audiobook Studio

### Book library and web reader

Open [Book library](http://192.168.1.153:8098/books) to paste a UABooks book or reader URL or browse the paginated catalog. The crawler downloads the published reader pages sequentially, captures the cover, title, author, translator, genre and chapter headings, and stores the parsed book in SQLite. Download progress is visible while pages are being saved. Pause or resume a download at any time. Interrupted downloads resume from the first missing page after a service restart. An already imported URL opens the same library entry.

Select **Read book** to open the local reader. It supports chapter links, page navigation and direct page numbers, adjustable typography, paper/white/night themes, focus mode and a saved reading position. Pages can be read as soon as they have downloaded.

Select **Create audiobook** after a book finishes downloading. The Studio receives every chapter and paragraph in source order as an editable draft project. The library then links directly to the existing Studio project, where narration direction, voice assignment, rendering and audio export use the normal production workflow.

The endpoints under `/api/books` are protected by the administrator authentication and write-request header. The crawler accepts UABooks detail and reader URLs on the site's HTTPS origin. It validates each returned reader page and prevents a partial crawl from creating a Studio project. Run `books_smoke.py` against a deployed service to verify the crawler, reader and Studio transfer.

Open [Audiobook Studio](http://192.168.1.153:8098/studio) using the existing administrator credentials. Import a UTF-8 EPUB, FB2, TXT or Markdown book (16 MiB upload, 2 million characters of extracted text), or paste text into a new project. Chapters and individually editable voice clips are stored in SQLite. The CUDA liltts engine is selected by default.

Use **Direct book** on a draft to analyze Ukrainian dialogue, detect speakers and emotions, assign a consistent engine and voice to each character, and propose scene ambience and effects. The Orange Pi runs Qwen2.5 1.5B Instruct through RKLLM when installed, with deterministic Ukrainian dialogue rules as a fallback. The coordinator verifies the exact original text and clip order before saving the direction. Review the cast and detected emotions, and use **Apply** to update all clips for a character. The two liltts CUDA voices support expressive delivery, while Supertonic 3 supplies ten additional voice profiles. The detected emotion remains visible in scene direction when the selected engine has neutral delivery.

The soundtrack panel controls music, ambience and one-shot effect gains. Each clip has an editable ambient scene, effect and effect offset. After rendering, **Export M4B** sends bounded batches of normalized speech to Audiobooker's mixer on the CM5, including contextual pauses, looping ambience, fades and peak limiting. Saving new sound settings invalidates the export so the book can be remixed from the existing speech. Play the finished audiobook in the Studio or download its chaptered M4B.

Render a clip, chapter or book. Studio clips use the same persistent local synthesis queue as Telegram. The scheduler submits one clip at a time when the global queue is clear. Completed clips can be played as soon as they are available. Export creates a chaptered M4B with title and author metadata. Studio audio lives in its project directory under `data/studio`, with its own lifetime beyond the ordinary Telegram job retention period. The current iteration supports narration-direction and book assembly. Scene-level music, sound-effect tracks and remote worker scheduling are subsequent plan milestones.

### Live CUDA speech API

`POST /api/speech/stream` accepts the ordinary synthesis request with the engine set to `liltts-gpu`. Use the administrator Basic credentials and the `X-TTS-Admin: 1` header. The response is a streaming binary body containing signed 16-bit little-endian PCM at 24,000 Hz, mono. The headers `X-Audio-Format`, `X-Audio-Sample-Rate`, `X-Audio-Channels` and `X-TTS-Job-Id` specify the format and the queued job ID.

```bash
curl --no-buffer --user admin \
  -H 'X-TTS-Admin: 1' -H 'Content-Type: application/json' \
  --data '{"text":"Доброго ранку! Ласкаво просимо додому.","prefs":{"engine":"liltts-gpu","voice":"Siren","style":"neutral","speed":1.0,"format":"wav"}}' \
  http://192.168.1.153:8098/api/speech/stream |
  ffplay -f s16le -ar 24000 -ac 1 -
```

Every registered engine supports the live PCM endpoint. liltts CUDA/CPU, HolosTTS INT8 and the local Piper engines emit audio as short text sections complete. HolosTTS CUDA and RK3588 acoustic modes emit PCM from the upstream decoder windows. Supertonic 3 uses fixed NPU shape buckets of 64, 128 and 256 tokens/latents and emits speech at sentence boundaries. Its duration predictor, text encoder and vocoder run on the NPU, and its FP32 vector estimator runs on the CPU. GrainSpeech emits vocoder PCM blocks through a resident native ARM64 NEON process. The standard job remains recorded so callers can query its completion state and download the finished WAV after streaming. The Studio and Sandbox expose engine-specific voice and speed controls. See the [Ukrainian voice comparison](../results/quality-ukrainian/README.md) for measurements and samples.

## Service architecture

The Rust process handles Telegram Bot API long polling, authenticated Axum HTTP routes, SQLite transactions, scheduling, cancellation, delivery retries, and FFmpeg encoding. It launches a Python text frontend and synthesis bridge, which keeps the ARM64 CUDA inference process resident and retains at most one CPU voice model in shared memory. The bridge emits sentence-level progress and writes one PCM WAV incrementally; FFmpeg then encodes the selected output. One local rendering job runs at a time to fit the Nano's 4 GB RAM. An optional Orange Pi CM5 worker executes one independent RK3588 NPU job concurrently. Telegram uploads use a separate delivery queue.

## Orange Pi distributed worker

For additional RK3588 devices, use the [distributed Docker Compose deployment](../deploy/README.md). The coordinator now supports authenticated enrollment, LAN discovery, independent worker capabilities, Prometheus metrics, audio encoding workers and a separate shared artifact volume. The original statically configured CM5 worker remains supported.

The CM5 worker is installed at /opt/jetson-tts-worker and listens on the private LAN port 8099. Its HTTP service only accepts the configured Jetson coordinator IP and a dedicated bearer credential. The coordinator owns all jobs, receipts, output files, and Telegram delivery. The worker streams bounded PCM chunks and progress events and holds a single NPU execution slot. Jobs retain their assigned engine, so an unavailable Orange Pi leaves its queued work pending while the Jetson can continue local work.

The CM5 engines include Piper Lada and Medium, **HolosTTS · RK3588 NPU acoustic + CPU vocoder**, **Supertonic 3 · RK3588 NPU + CPU estimator**, **Supertonic 3 · RK3588 CPU**, and **GrainSpeech · native ARM64 CPU**. Supertonic has ten Ukrainian voice profiles and a lexical stress dictionary. To resolve ambiguous pronunciations manually, insert a combining acute accent, for example за́мок and замо́к. Supertonic uses eight denoising steps and optional inline expression tags in the text, while liltts provides engine-controlled emotional styles. Select engines in Telegram, the Sandbox, or the Studio's voice inspector. The Studio dispatches one compatible clip to each available device, preserving chapter order. Automatic book direction uses Supertonic NPU for narration when the worker reports availability, and expressive liltts voices for principal characters.

## Speech sandbox and node controls

Open [Speech sandbox](http://192.168.1.153:8098/sandbox) to audition any configured engine, voice, emotion and speed. Live PCM playback uses Web Audio, and both test cards can run concurrently for a side-by-side comparison. The sandbox shows time to first PCM, generated audio duration, total elapsed time, relative speed, progress, and the downloadable result. For CPU engines select a finished WAV, MP3, Opus or M4B.

Pause or resume the Jetson and CM5 queues independently. Pausing one device leaves its pending work in the durable queue, lets its active job finish, and allows the other device to accept jobs. The global pause remains available in the synthesis console. The sandbox shows hardware readiness, utilization, temperature, memory and queued work.

The sound-design audition includes both dry narration and a mixed three-speaker Ukrainian scene. The gain sliders and cue offset call the real Audiobooker mixer on the CM5, returning an adjustable WAV preview. The installed reference checkout and the demonstration scene from [benchmark_audiobooker.py](../src/benchmarks/benchmark_audiobooker.py) supply the six speech fragments and three test cue assets.

On the coordinator configure the following in the existing protected service environment:

```dotenv
TTS_CM5_URL=http://192.168.1.151:8099
TTS_CM5_TOKEN=<dedicated-shared-secret>
```

The CM5 uses Python 3.12, RKNN Toolkit Lite2 2.5.0, ONNX Runtime 1.22.1 and Piper 1.9.2. Prepare the model files with [prepare_piper_npu.py](../src/prepare/prepare_piper_npu.py) and [compile_piper_rknn.py](../src/prepare/compile_piper_rknn.py); copy each encoder.onnx, decoder.onnx, decoder-30.rknn and original voice configuration into models/lada and models/medium on the CM5. Install the matching Rockchip librknnrt.so from the [official SDK](https://github.com/airockchip/rknn-toolkit2) in the system runtime library path.

Install the worker code with [install-cm5-service.sh](../scripts/install-cm5-service.sh), setting TTS_CM5_BIND, TTS_CM5_COORDINATOR and the same TTS_CM5_TOKEN through the protected environment. Keep the environment file out of Git. The script creates and enables the systemd worker.

Install the extra voice bundles with [prepare-cm5-voices.sh](../scripts/prepare-cm5-voices.sh) on the CM5 after installing the Debian build prerequisites `g++ libutf8proc-dev nlohmann-json3-dev curl git`. The script downloads pinned original Supertonic ONNX assets, three precompiled RK3588 buckets, the Ukrainian stress dictionary and the TalkToMe GrainSpeech voices and source, then builds the headless PCM bridge. Restart the CM5 service when its queue is idle. Both families remain offline during synthesis. Supertonic 3's model license is OpenRAIL-M and GrainSpeech/TalkToMe's voice provenance is described upstream. Holos accelerator preparation and hardware verification are described in [the Holos report](../results/quality-ukrainian/holos-accelerator/README.md).

For full-book production, the worker's working directory contains the Audiobooker checkout and its Python dependencies, including soundfile, NumPy and pedalboard. Prepare the soundtrack library using `.venv/bin/python source/src/prepare/prepare_book_assets.py --out book-assets`. This creates local WAV assets and a source/license manifest. The optional cast model is installed under `cast-llm/` with the [RKLLM 1.2.3 SDK server module and ARM64 runtime](https://github.com/airockchip/rknn-llm), and the [RK3588 Qwen2.5 1.5B W8A8 model](https://huggingface.co/HanzoHuang/Qwen2.5-1.5B-Instruct-RKLLM/tree/main/RK3588) saved as `qwen2.5-1.5b.rkllm`. The current deployment uses the Audiobooker revision recorded in the CM5 report. Restart the CM5 service after installing the assets.

The live speech endpoint returns PCM at each engine's native sample rate, specified in the response headers (16 kHz, 22.05 kHz, 24 kHz or 44.1 kHz). For the original measurements and reference projects, see [the CM5 report](../results/cm5/README.md) and [the voice comparison](../results/quality-ukrainian/README.md).

The native CUDA binaries use the existing ONNX Runtime 1.11 GPU library. The Python bridge uses the ONNX Runtime 1.20 CPU environment tested in the [research report](../README.md). Holos and liltts each retain their GPU process for consecutive jobs, and switching between them releases the previous GPU process to fit the Nano's shared memory.

URL extraction uses a bounded HTTP fetch inside Rust. Each request and redirect is checked against public network addresses, with DNS results pinned for the connection. The fetcher accepts HTML or plain text, limits downloads to 3 MiB and applies a 20-second overall download deadline. The extracted text is subject to the same queue and character limits as other inputs. Websites that require a login, client-side JavaScript, or provide no readable article need their text pasted into the bot.

## Install on the tested board

The repository root is the research workspace prepared earlier. The model caches, native library and Python environment are expected under that root.

```bash
cd ~/nv-jetson-tts-research
.venv/bin/python src/prepare/prepare.py liltts piper holos-int8
ORT=.cache/ort111gpu/onnxruntime-linux-aarch64-gpu-1.11.0
g++ -std=c++14 -O2 -I"$ORT/include" src/native/native_probe.cpp -L"$ORT/lib" -lonnxruntime -o .cache/native_probe
cd bot
cargo build --release --locked -j2
bash install-service.sh
```

The tested Nano uses its existing FFmpeg 3.4 installation with MP3, Opus, PCM and AAC encoders. The install script creates a user systemd unit and `~/.config/jetson-tts-bot.env` with permissions 600. It generates an administrator password once and preserves the bot token and settings on subsequent installs.

After creating a bot with [BotFather](https://core.telegram.org/bots/features#botfather), enter its token on the Jetson without echoing it to the terminal.

```bash
cd ~/nv-jetson-tts-research/bot
../.venv/bin/python set-token.py
```

The helper restarts the user service. Open the bot in Telegram and send `/start`. The admin interface operates before the Telegram token is supplied, so local test jobs can be rendered immediately.

### Administrator interface

Open the device on the local network at `http://192.168.1.153:8098/` and authenticate using username `admin` and the generated `TTS_ADMIN_PASSWORD`. The deployment listens on the Nano's interfaces with admin authentication; put it behind HTTPS or use an encrypted private-network path if accessing it beyond your local network.

The web console shows real queue and user state, synthesis and delivery status, progress, created audio, device memory readings and GPU utilization. Only an authenticated administrator can access its routes. Mutation requests also require a custom same-origin request header.

### Configuration and controls

| Environment variable | Initial setting |
| --- | --- |
| `TTS_BOT_TOKEN` | Empty until you configure BotFather |
| `TTS_ADMIN_BIND` | `0.0.0.0:8098` |
| `TTS_ADMIN_PASSWORD` | Securely generated password |
| `TTS_MAX_CHARS` | 50,000 per synthesis |
| `TTS_DAILY_CHARS` | 100,000 per Telegram account per 24 hours |
| `TTS_PER_USER_LIMIT` | 3 active jobs |
| `TTS_QUEUE_LIMIT` | 50 active jobs globally |
| `TTS_RETENTION_HOURS` | 24 hours for job audio and underlying text |
| `TTS_PREWARM_GPU` | 1 |

The queue and preferences survive a restart, including its paused state. Synthesis interrupted by restart returns to the queue. Telegram status messages use the recent synthesis rates for each engine and the progress so far to estimate processing time, including queued jobs ahead and approximate encoding and upload times. Estimates are approximate and the wait is unknown while the queue is paused. Administrators may download retained audio and retry synthesis up to three attempts for the same job; failed Telegram delivery is retried separately. Generated files and SQLite data live under `bot/data/` on the board. Retention expires job audio and source text, while the metadata/history remains visible.

```bash
systemctl --user status jetson-tts-bot
journalctl --user -u jetson-tts-bot -f
systemctl --user restart jetson-tts-bot
loginctl show-user "$USER" -p Linger
```

## Verification

The integration test drives the real release binary using a local mock Telegram server. No external Telegram account or token is needed for it. It verifies private-chat messages, forwarded plain text from a channel and a hidden sender (including text beginning with a slash command), settings/menu callbacks, different users, text document download, deduplication, per-user queue limits, queue pause/resume, blocking and cancellation, audio codecs, upload method selection, administrator authentication, administrator downloading, and restart persistence.

```bash
cd ~/nv-jetson-tts-research/bot
../.venv/bin/python smoke_test.py --research .. \
  --binary target/release/jetson-tts-bot --output smoke-results
```

The test uses the actual Nano GPU and CPU voices and generates MP3, Opus, WAV and M4B examples. Its temporary SQLite database is independent of the deployed service. A true Telegram connection is enabled by the BotFather token; the mock tests validate requests and multipart delivery locally first.

### Results on the deployed Jetson

The [integration report](smoke-results/summary.json) records five independent simulated users, successful preference changes, a deduplicated message, enforced per-user limits, a blocked/cancelled user, successful synthesis and mock uploads in all requested formats, and queue/user persistence across a service restart. The CUDA engine remained resident during the intervening Piper jobs. The captured hardware readings peaked at 1,940 MB system RAM and 97% GPU utilization, with zero swap usage during the test.

The [codec segmentation test](smoke-results/segment-smoke.json) verifies the FFmpeg segment muxers for all four formats using one-second sections of the generated audio. The live deployed admin interface also generated and downloaded [a GPU MP3](smoke-results/deployed-admin.mp3) and [a CPU WAV](smoke-results/deployed-cpu.wav). Desktop and mobile browser inspection produced no JavaScript/network errors or horizontal document overflow in the [dashboard verification](smoke-results/dashboard-verification.json).

The [forwarded-text integration report](smoke-results/forwarded/summary.json) validates forwards from a channel and a hidden sender. It confirms the original text is retained, leading slash commands are read aloud, the forwarding user's engine/voice/format preferences are used, and a duplicate delivery creates only one job.

The [typing-indicator integration report](smoke-results/typing/summary.json) covers a 92-second forwarded audiobook excerpt. The mock Telegram server received five `sendChatAction` requests with `typing` at four-second intervals during processing, followed by the MP3 upload. It received no further typing actions after delivery and no typing actions for jobs waiting in the paused queue.

The [live progress integration report](smoke-results/progress/summary.json) verifies updates to the same Telegram message during a 92-second GPU synthesis. The [captured status messages](smoke-results/progress/progress-messages.json) include 28%, 57%, 88% and 100% progress, decreasing time estimates, the next job advancing from queue position two to one, and final delivery. The test also confirms the message ID survives a restart and is reused for a cancellation update.

The [formatted Telegram interface test](smoke-results/telegram-ui/summary.json) verifies the live rendered audio duration, final synthesis time and real-time speed, and the reply-to-source parameters for MP3, Opus, WAV and M4B uploads. The captured [progress messages](smoke-results/telegram-ui/progress-messages.json) demonstrate the new layout, with 1m 32s of CUDA-generated audio rendered in 13.8 seconds (6.7× real time).

The [article extraction comparison](smoke-results/article/framework-comparison.json) uses the user's Korrespondent page. Trafilatura and readability-lxml were evaluated on the saved HTML on the desktop. On the Nano, the selected Rust extractor preserves all seven article content blocks and the headline while excluding the publisher's social-channel promotion. The [end-to-end article report](smoke-results/article/summary.json) confirms a 1,524-character article produced 103.2 seconds of audio in 12.9 seconds of CUDA synthesis, used its original extraction-status message and replied to the submitted URL. The [generated MP3](smoke-results/article/article.mp3) is available for listening.

The [guide test](smoke-results/guide/summary.json) exercises `/start`, `/help`, the inline guide button, and navigation back to the main menu without loading a speech model. The [captured messages](smoke-results/guide/guide-messages.json) include the actual Ukrainian onboarding and guide text.

The user service is enabled with user lingering and is listening at `http://192.168.1.153:8098/`. Telegram is configured and connected as [@tson_nano_ttsbot](https://t.me/tson_nano_ttsbot).
