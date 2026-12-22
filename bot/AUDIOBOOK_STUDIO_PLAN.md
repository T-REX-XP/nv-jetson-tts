# Audiobook Studio — implementation plan

Status — Studio and two-device CUDA/RK3588 NPU rendering deployed. See the [Nano results](../results/studio-nano/README.md) and [CM5 results](../results/cm5/README.md). Book import, persistent chapter/clip editor, RKLLM-assisted Ukrainian dialogue direction, editable character voices, integrated Audiobooker soundtrack controls, concurrent clip rendering, seekable previews, chaptered M4B export and live PCM streaming on both nodes are implemented. The complete [Фарбований Лис production](../results/full-book/README.md) exercises the deployed full-book workflow with 68 clips. Advanced casting review, voice references, audio quality assessment and multitrack timelines are subsequent milestones.

## 1. Product and current baseline

Add **Audiobook Studio** to the existing authenticated web console at `http://192.168.1.153:8098/`. A studio project represents a book with chapters, a persistent cast, editable scenes, an audio timeline and reusable renders. The existing Telegram bot, short text synthesis and Home Assistant-oriented work continue to use the same service and their current queue behavior.

The current application has a Rust/Axum server, SQLite job database, a browser interface with embedded HTML/CSS/JavaScript, a Python synthesis bridge, native CUDA inference and FFmpeg encoding. It already supports multiple users, four output formats, forwarded text, URL extraction, cancellation, delivery retries and persistent progress. See [the bot documentation](README.md).

Measured on the actual original 4 GB Jetson Nano:

| Engine | Mode | Narration speed | Evidence |
| --- | --- | ---: | --- |
| liltts | Adapted CUDA graph | 9.39× real time | Native warm inference benchmark |
| liltts | Deployed article-to-audio path | 8.0× real time | 103.2 s audio in 12.9 s synthesis |
| Piper Lada | CPU, four threads | 5.18× | Existing narration benchmark |
| Piper Ukrainian Medium | CPU, four threads | 3.16× | Existing narration benchmark |
| HolosTTS INT8 | CPU, four threads | 0.90× | Existing narration benchmark, 856 MiB peak process RSS |
| HolosTTS INT8 streaming | CPU, four threads | 0.49× | Existing narration benchmark, 823 MiB peak process RSS |

The native liltts benchmark covers model inference, while the article test includes the text frontend and generation. Use the same end-to-end timing protocol for subsequent cross-engine comparisons. Existing artifacts include the [benchmark report](../README.md), [Holos narration sample](../results/nano/holos-int8-cpu-4t-narration.wav), and [article integration results](smoke-results/article/summary.json).

## 2. Creator Studio workflow and interface

Add a Studio navigation entry and a Nodes panel using the existing dashboard design system. The Studio initially lives behind the existing administrator authentication.

1. **Project library** — create, duplicate, reopen and archive books. Display metadata, cover, chapters, processing state, audio duration, ETA and rendered chapters ready to download.
2. **Book import** — EPUB, FB2, UTF-8 TXT/Markdown initially. Add text-layer PDF and DOCX import in the second importer pass, with preview and a clear indication when scanned PDFs need OCR. Preserve EPUB spine order, navigation, chapter titles, paragraphs, dialogue punctuation and book metadata. Allow a pasted chapter and imported article from the existing URL extractor. Evaluate the maintained [Epub Rust library](https://docs.rs/epub/latest/epub/) and [Calibre conversion tools](https://manual.calibre-ebook.com/generated/en/ebook-convert.html) against reference files before selecting the import paths.
3. **Chapter editor** — chapter list on the left, source manuscript and segment rows in the main area, an inspector for selected character, voice, emotion, strength, tempo, pronunciation and effects. Each scene has a playback preview, regeneration action and lock for approved assignments.
4. **Cast and voices** — detect characters, show aliases and dialogue assignments, select a narrator and stable voices for each role, preview the same line across tested engines, merge mistaken identities and allow overrides. Store approved voice references and reusable engine-specific profiles with their provenance.
5. **Sound design** — scene-level ambience suggestions, music beds and timed sound effects on separate tracks. Provide gain, fades, mute/solo, looping and cue positioning, with preview of the dry speech and combined mix. Start with a simple track timeline and time-based editing of cues before adding advanced waveform editing.
6. **Render and export** — render a line, scene, chapter or whole book. Show per-stage progress, device assignments, failed segments and ETA. Download completed chapters during the render. Export chaptered M4B with cover, title and author, individual MP3 chapters, WAV master files and optional separate narration, ambience, music and SFX stems.
7. **Nodes and benchmarks** — show online/offline workers, capabilities, model versions, free memory, accelerator and CPU telemetry, assigned tasks, throughput and benchmark reports. Provide node activation controls and an optional engine/node preference for a book.

Long-lived studio projects have their own storage and cleanup settings. Estimate space before rendering and preview the chapter tree before accepting an imported source.

Stream uploads to disk, inspect media type and format, and bound archive expansion, file counts and imported text by the configured project capacity. Use safe archive/XML readers with network access disabled during import. Parse documents within the assigned worker's resource budget. Treat scanned PDF OCR, missing metadata and unsupported imports as explicit review states. Book files, voice samples and sound assets stay private to the authenticated studio.

## 3. Audiobook production pipeline

```mermaid
flowchart TD
    A[Import EPUB, FB2 or text] --> B[Normalize and preserve chapters and source spans]
    B --> C[Detect speakers, emotions and scene cues]
    C --> D[Review cast and directed script]
    D --> E[Independent narration segment tasks]
    D --> F[Select or generate music and sound assets]
    E --> G[Transcription and audio quality checks]
    F --> H[Chapter timeline]
    G --> H
    H --> I[FFmpeg chapter render and mastering]
    I --> J[Chaptered M4B, MP3 and WAV exports]
```

### Automatic direction

- Normalize text deterministically and assign stable IDs and original source positions to blocks. Store the source and any pronunciation or rendering corrections separately. Chapter processing preserves every spoken span and its order. Offer optional section skips for front matter, tables and notes, with their state recorded explicitly by the importer or editor.
- A two-pass planner first builds a book-level character and alias registry, then labels dialogue and scene transitions in chapter context. Fetch surrounding blocks and the current cast as context. A local language model returns a constrained object containing existing segment IDs or validated span boundaries, `speaker_id`, emotion, intensity, tempo, pauses and proposed ambience/SFX cues. Original prose is never generated again by the planner. Validate all IDs, output types, span coverage and allowed values before committing.
- Candidate planner backends include Qwen3 0.6B and higher-capacity 1.5–2B-class instruct models on Orange Pi via RKLLM or CPU via llama.cpp. Select the model by measured Ukrainian speaker attribution, emotion usefulness, JSON reliability and throughput. Use llama.cpp grammar-constrained JSON where available. RKLLM output is validated in Rust, with bounded retries and deterministic narrator defaults for unresolved segments. Review low-confidence dialogue boundaries and character aliases in the studio. [Rockchip RKLLM benchmarks](https://github.com/airockchip/rknn-llm/blob/main/benchmark.md) · [llama.cpp structured output](https://github.com/ggml-org/llama.cpp/tree/master/grammars).
- Assign a consistent voice per character across the book, using the engine and model fingerprint in that voice profile. A character can share a voice when the selected engine has a limited palette, or the editor can select more distinct voices from the validated Holos/Mova profiles. Voice swaps are explicit edits.
- Expand the local liltts adapter to expose emotion intensity, weighted emotion mixes and inline tempo changes supported by the upstream ONNX export. Verify text stress and audio parity through the existing native CUDA graph and CPU runtime. The adapter exposes engine-specific controls so the planner can map actions to the capabilities of each voice. [liltts upstream](https://github.com/skypro1111/liltts).
- Create the narration in sentence- or utterance-sized jobs. Keep a stable order and voice assignment, with engine-aware chunking limits and pauses. The renderer uses per-segment audio and timings to anchor the planned cues. Cue types include ambience, background music, one-shot effects and intentional silence. The editor can approve or change all generated directions before a full-book render.

### Sound design and mastering

- Build a reusable local sound library with licensed ambient loops, footsteps, weather, doors, impacts and instrumental music. Give each asset tags, duration, checksum, usage rights, source and attribution. Allow administrator uploads and provide search and preview. Start with a practical curated library, including sounds with confirmed reuse permissions from sites such as [Freesound](https://freesound.org/help/faq/).
- The scene planner proposes cues from the existing catalogue and creates text prompts for missing sounds. Search and rank the library by environment, action and mood. Reuse existing sounds across books through their content hashes. Add optional generated sound and music assets via a worker that has a validated model or a configured provider. [Stable Audio 3 Small-SFX](https://huggingface.co/stabilityai/stable-audio-3-small-sfx) and [Small Music](https://stability.ai/guides/stable-audio-3-model-comparison-guide) are 433M-parameter CPU-capable candidates; benchmark RAM, dependencies and inference on our devices before enabling on-device generation.
- Render dry dialogue, ambience, music and SFX as separate tracks, then align them by segment anchors and measured audio durations. FFmpeg handles resampling, fades, looped ambience, stereo mixing and dialogue ducking. Generate per-chapter masters on disk and apply consistent loudness and peak limits. Offer a configurable default mastering profile (for example -18 LUFS integrated and -1 dBTP maximum); verify the installed FFmpeg filters on both nodes and test the loudness report. [FFmpeg audio filters](https://ffmpeg.org/ffmpeg-filters.html).
- Write chapter markers and cover metadata using FFmpeg's supported chapter metadata format. Validate the output with ffprobe and playback in an audiobook player. Continue to support chapter files for selective replacement rather than rendering the entire book after a single change. [FFmpeg metadata and chapters](https://ffmpeg.org/ffmpeg-formats.html#Metadata-1).

## 4. Model integration and benchmark matrix

| Model | Primary role | Jetson Nano | Orange Pi CM5 |
| --- | --- | --- | --- |
| liltts v2 | Fast expressive Ukrainian narrator, two voices | Existing CUDA deployment; extend controls | Optional CPU/ONNX benchmark for extra render slots |
| HolosTTS INT8 | Additional Ukrainian character voices, cloning | Retest existing 0.90× CPU result with long passages and voice profiles | Test CPU INT8 and compare speed/RAM |
| Mova TTS Q4_K_M | Ukrainian long-form narration and voice cloning | Test CPU-first 0.6 GB GGUF, codec and text frontend | Test CPU Q4/Q8, especially with larger RAM |
| Piper | Neutral voices and fast fallback for alerts | Existing CPU integration | Test CPU and optional compatible NPU conversion |
| Small instruct LLM | Speaker, emotion, scene and sound-cue analysis | CPU fallback for small passages | Preferred: CPU/GGUF baseline, then compatible RKLLM NPU model |
| Multilingual Whisper | Verify dry narration and detect missing/repeated words | CPU fallback if resources are available | CPU baseline, then evaluate multilingual RKNN acceleration |
| Stable Audio Small / optional remote SFX | Sound/music asset generation | Assess feasibility only after measuring memory | Candidate for RAM and latency tests; library playback and FFmpeg remain available regardless |

[HolosTTS](https://github.com/patriotyk/HolosTTS) supports ONNX CPU INT8/FP32 and reusable speaker embeddings. Evaluate narration and expressive voice transfer with approved voice samples; treat model emotion capabilities as measured rather than assuming liltts-style tags. [Mova TTS](https://huggingface.co/Mikhailo/mova-tts) offers Q4_K_M and Q8_0 versions, with the codec requiring gated Hugging Face access. Its Python package declares llama-cpp-python and additional codec dependencies. Check Python 3.11, ARM64 wheels or source builds and glibc 2.27 compatibility on the Nano in a separate environment. Start with prebuilt CPU-compatible ONNX decoding if available and keep the shipped JetPack/CUDA runtime for liltts. [Mova package](https://github.com/MykhailoMS/mova-tts).

Use the existing [benchmark.py](../src/benchmarks/benchmark.py) and extend it for the same set of scenarios, keeping each model in an isolated runtime and loading one resource-intensive model at a time on the Nano. Compare cold load, warm inference, frontend time, wall-clock time for 5–10 minutes of finished narration, real-time factor (RTF), first audio, CPU/GPU/NPU use, peak RSS/system RAM including codec, swap, temperature, audio validity, detected WER/CER, speaker consistency, stress, emotional controllability and subjective listening quality. Record the model hash, version, hardware configuration, settings, reference voices and generated samples. Repeat each short case three times and run a longer stability sample.

**Acceptance for an engine** — successfully finishes long-form Ukrainian and relevant English test passages, produces finite audio and sustains stable memory and temperature. Compare intelligibility, pronunciation, missing/repeated text and voice quality before enabling it in the studio. Select the best-performing device for each engine; report failed builds or unsuitable throughput instead of forcing production enablement.

The benchmark fixture includes original/licensed Ukrainian narration with dialogue, names, homographs, numbers, stress marks, whispering, excitement, sadness and scene transitions; a shorter English fixture; and a multi-character chapter with known speaker and cue annotations. Keep a fixed reference for comparing implementations.

## 5. Multi-node execution with Orange Pi CM5

The original Nano has 4 GB of shared RAM, a Maxwell GPU, CUDA 10.2 and Ubuntu 18.04 / glibc 2.27. The Orange Pi CM5 uses RK3588S (four Cortex-A76 and four Cortex-A55 cores, Mali-G610 and a 6-TOPS Rockchip NPU), with different RAM options. Verify the user's installed RAM, Linux image, NPU driver/runtime and thermal limits before model selection. [Orange Pi CM5 specifications](https://www.cnx-software.com/2024/07/03/orange-pi-cm5-a-raspberry-pi-cm4-alternative-with-up-to-16gb-ram-256gb-emmc-flash/) · [NVIDIA Jetson Nano](https://developer.nvidia.com/embedded/jetson-nano).

```mermaid
flowchart LR
    UI[Studio web UI and Telegram bot] --> C[Rust coordinator / SQLite / project storage]
    C <--> J[Jetson Nano worker — CUDA liltts and selected CPU engines]
    C <--> O[Orange Pi CM5 worker — scene analysis, TTS, QA, FFmpeg]
    C <--> N[Additional Linux or GPU workers]
```

Start with the existing Nano as the coordinator and local CUDA worker, with the Orange Pi joining over Ethernet as an independent worker. Keep the coordinator relocatable if the Pi has more suitable project storage or uptime. Each node executes complete compatible segments or pipeline stages. Inference for different chapters and characters can overlap, as can scene analysis, synthesis, QA and mixing. GPU/NPU model weights and memory remain local to each node.

### Proposed assignments after benchmarking

- **Jetson Nano** — resident CUDA liltts narration; short Telegram and smart-home jobs have higher queue priority than studio batch segments. Holos/Mova run only when the resource budget allows. A shared local resource controller arbitrates the existing and studio queue so only one large GPU session is active at a time.
- **RK3588 accelerated narration** — the initial Ukrainian Piper split and RKNN conversion are prepared for both Lada and Ukrainian Medium. Start with the 30-frame vocoder and overlapping windows. Use the existing CPU text/latent encoder and the Rockchip NPU for waveform decoding, then measure time to first audio, real-time factor, NPU utilization, power, temperature and quality on the actual CM5. Use the local CUDA stream for the Jetson's existing model. [Luna1 Voice](https://github.com/Luna-Inference/luna1-voice) and [rkvoice-stream](https://github.com/suharvest/rkvoice-stream) are useful streaming implementation references.
- **Orange Pi CM5** — prioritize book/scene analysis, Whisper verification, mixing and other CPU-capable voices. With 2–4 GB RAM, choose a small model sequentially and use low-memory tasks. With 8–16 GB RAM, evaluate Mova/Holos alongside scene analysis and QA. Schedule simultaneous models only when measured memory allows it.
- **NPU** — Rockchip's RKLLM supports model conversion and its vendor benchmark has entries for Qwen3 0.6B (32.91 tokens/s and 791 MB at 128-token input) and Qwen2.5 1.5B (16.69 tokens/s and 1,689 MB). These are indicative model/SDK results on RK3588, not our CM5 measurements. Start with the compatible text-analysis model, then evaluate further NPU workloads. [RKLLM benchmark](https://github.com/airockchip/rknn-llm/blob/main/benchmark.md) · [RKNN Toolkit](https://github.com/airockchip/rknn-toolkit2).
- **Whisper and TTS on NPU** — Rockchip has official [Whisper](https://github.com/airockchip/rknn_model_zoo/tree/main/examples/whisper) and [MMS-TTS](https://github.com/airockchip/rknn_model_zoo/tree/main/examples/mms_tts) examples for RK3588. The Whisper reference example is configured for English/Chinese and MMS uses an English checkpoint. Establish a multilingual whisper.cpp CPU baseline, then validate NPU conversion against Ukrainian and test model-specific TTS graph conversion only if worthwhile. MMS Ukrainian weights are licensed CC BY-NC 4.0, so that model's role is a noncommercial compatibility experiment unless licensing allows the intended use.
- **More nodes** — any node with a matching render backend can claim work dynamically. A larger desktop GPU can provide remote SFX/music generation or alternate expressive models. A modest board can perform lightweight text imports or audio processing.

### Coordinator and task protocol

Use the current Rust service as the single owner of SQLite and artifact metadata. A lightweight authenticated worker service connects to it and advertises the node ID, runtime/engine versions, available memory, hardware capabilities and resource slots. Workers pull compatible jobs, heartbeat with a timed lease, report progress and upload the finished artifact plus checksum. The scheduler records priorities, dependencies, attempt numbers and node assignment. A retry or cancellation invalidates old attempts; reclaims are idempotent and late/duplicate results cannot replace an approved artifact. Chapters can finish in any order and are assembled in original order.

Proposed durable records in the existing SQLite database:

| Record | Purpose |
| --- | --- |
| `studio_projects`, `studio_chapters` | Source hash, metadata, chapter order, revisions and current state |
| `studio_segments` | Stable text spans, speaker assignment, direction, manual locks and render status |
| `studio_cast`, `voice_profiles` | Character aliases, narrator, voice references, chosen engine and model revision |
| `studio_cues`, `audio_assets` | Timeline anchors, fades, levels, asset hashes, provenance and licenses |
| `studio_tasks`, `studio_artifacts` | Dependencies, priority, lease/attempt, progress, content hash, output metadata and cache references |
| `worker_nodes` | Registered capabilities, endpoint identity, last heartbeat, capacity and observed performance |

Add versioned project and chapter API routes under `/api/studio`, with separate typed worker registration, claim, heartbeat and result-upload endpoints. The existing job routes remain available to Telegram and the synthesis console. A project can move from import through analysis, review, render, QA and export, with cancellation and restart recovery recorded durably at each stage.

Store project source, chapters, cast and outputs in a durable studio area. Use a separate artifact cache keyed by source span, voice, controls, model version, revisions and verified compatible backend configuration. Transfer audio over the LAN as files/streams, with verified checksums and atomic commits. Avoid shared SQLite writes from worker machines. Support disconnection and reconnection, graceful draining and local fallback. Integrate with the admin UI's existing auth; use per-node worker credentials and limit task execution to supported typed operations on the trusted network.

For sizing, one hour of 24 kHz mono PCM16 is about 173 MB, and 48 kHz stereo PCM16 is about 691 MB before intermediate stems. Store project artifacts on suitable persistent storage and stream files instead of keeping a whole book in RAM. Measure network transfer, disk usage and render throughput. Independent segments on two compatible workers can approach the sum of their measured throughputs; processing different stages in parallel reduces the time on the critical path. Actual speedup depends on model compatibility, cast constraints, planning, QA and mixing.

## 6. Existing project validation and reuse candidates

Documentation, public repository contents and GitHub license metadata reviewed. Run the indicated functional tests during the first implementation phase using the shared benchmark fixture.

| Project | License | Relevant implementation | Validation task |
| --- | --- | --- | --- |
| [Folivox](https://github.com/vatavale/folivox) | Apache-2.0 | Book import, chapter journal, multiple engines, Whisper retakes and chapter export | Run an importer/QA smoke case on the workstation; verify Ukrainian normalization, restart behavior, chapter markers and memory/runtime dependencies. Its full engine stack has modern Torch/Whisper dependencies to assess before deploying on ARM. |
| [Audiobooker](https://github.com/draca-glitch/Audiobooker) | MIT | Cast configuration, per-character narration, chapter cache, SFX and ambient tracks | Render a small manual-cast chapter with its tests and inspect scene/cue schema, cache keys, deterministic rerenders and FFmpeg output. |
| [AI Storyteller](https://github.com/Ahmad1765/ai-storyteller) | MIT | Dialogue attribution, cast UI, event/ambient mappings and FFmpeg mixing | Validate chapter parsing and a local voice/sound preview; examine how its heuristics behave with Ukrainian dialogue dashes and ambiguous speakers. |
| [Kenkui](https://github.com/D1zzl3D0p/kenkui) | Apache-2.0 | CPU audiobook pipeline, speaker discovery, cast consistency and resumable render | Test ebook/spoken-script output and voice-neutral chapter parsing; evaluate applicability to Ukrainian models. |
| [ebook2audiobook](https://github.com/DrewThomasson/ebook2audiobook) | Apache-2.0 | Import of multiple formats, chapters and independent language/TTS adapters | Verify EPUB/FB2 import, metadata, chunk splitting and M4B chapter export as additional reference implementations. |

These are candidates for selective reuse of parsing, storage, cast, QA and audio-processing concepts with their applicable licenses and notices. Keep the Rust coordinator and existing lightweight web UI as the product's integration point; use Python, ONNX, native executables and FFmpeg inside worker adapters when they provide established capabilities. The validation report should record exact revisions, tested features, limitations and whether reuse or an independent implementation is appropriate for each component.

## 7. Implementation stages and acceptance criteria

| Stage | Work | Exit condition |
| --- | --- | --- |
| **1. Device and model research** | Inventory Orange Pi OS/RAM/storage/NPU; test Holos INT8 and Mova Q4 on Nano, compare compatible Pi runtimes, evaluate local planner and Whisper; run the reference-project validations. Record existing liltts baseline under the same test protocol. | Saved benchmark matrix and sample audio; chosen engines and node placement with verified installability; no disruption to the deployed service. |
| **2. Studio foundation** | Add SQLite migrations, project storage, book importer, library and chapter editor, manual cast, segment preview, durable task queue and basic chaptered export. Local worker uses existing synthesis logic. | Import a real book, render a chapter, resume after restart, preserve source text and chapter order, download playable chaptered M4B. Existing Telegram/web integration tests pass. |
| **3. Worker network** | Register the Orange Pi with capability-aware worker tasks, leased claims, heartbeat, idempotent artifact commit, node status and fair scheduling between batch/short jobs. | Render one project using both devices; demonstrate parallel tasks, recovery when a node disconnects, correct ordering, and no duplicate output after retry. Measure one-node versus two-node wall time. |
| **4. Automatic direction and voices** | Add the two-pass planner, cast auto-assignment, emotion/speed control, advanced liltts inputs, tested Holos/Mova adapters, pronunciation editing and preview/revision controls. | Annotated multi-character Ukrainian fixture passes exact spoken-span coverage, consistent cast across chapters, editable voice/emotion choices, and human listening checks. Report dialogue and emotion agreement and flag uncertain assignments for review. |
| **5. Sound design and mastering** | Auto-select ambience, music and effects from the library, optional generated assets on validated workers, timeline editor, stem mixing, loudness, per-chapter exports and cue previews. | Render a scene with distinguishable voices, audible but balanced sound beds and timed effects. Gain/fades and individual cues editable; dry voice unchanged; master passes loudness/peak checks and chapter metadata validation. |
| **6. Full-book validation and deployment** | Whisper verification of dry speech, missing/repeated text detection, targeted retakes, 10–30 minute editorial sample and one-hour endurance render, interrupted/restarted jobs, disk cleanup, node failures and UI mobile/desktop checks. | All chapters in order with metadata and complete content; configurable WER/CER flags calibrated from the validation fixture, no invalid/silent clips, playable export, measured resource headroom and throughput, documentation and deployed service verification. |

Quality checks operate on dry speech before mixing so ambience does not contaminate the transcript comparison. Store normalized ASR output, WER/CER and timing flags for each segment. Use a bounded retry for obvious content failures and surface unresolved discrepancies for review. Test Ukrainian numbers, stress, dialogue and names rather than relying solely on ASR scores; calibrate thresholds against reference recordings and listening results. Keep completed work available through a restart, preserving locked voice assignments, scene edits and existing artifacts.

## 8. Inputs needed for the hardware stage

- Orange Pi CM5 RAM, operating system/kernel, storage device/capacity, Ethernet or Wi-Fi and SSH address/username. A node identifier and authorized access allow actual benchmarking and NPU inventory.
- Hugging Face access to the gated NeuCodec components for Mova TTS, if current access cannot download them. We can complete the Holos and existing-runtime measurements while that is pending.
- One sample book/chapter for editorial review, ideally Ukrainian with dialogue and scene changes. Use our original/licensed benchmark fixture as a reproducible baseline.

Planning is complete when the proposed stages and local-first architecture are accepted. Implementation begins with Stage 1, including the actual hardware measurements and project smoke tests.
