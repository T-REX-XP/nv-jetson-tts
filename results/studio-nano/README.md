# Audiobook Studio and accelerator validation

Tested on the original Jetson Nano 4 GB running JetPack 4 / CUDA 10.2. The Orange Pi CM5 is reserved for the next physical-device test.

## Jetson Nano results

| Test | Result | Evidence |
|---|---:|---|
| liltts CUDA, HTTP streamed narration | 43.13 s audio in 5.61 s, 7.69× real time; first PCM at 0.77 s | [Live stream and book test](studio-smoke.json) |
| liltts CUDA, streamed PCM parity | Identical to the finalized WAV | [Live stream sample](cuda-live-stream.wav) |
| Holos INT8, three alternating voices, CPU | 0.922× real time, median RTF 1.085; 827 MiB peak process RSS | [Scene benchmark](holos-int8-scene.json), [audio](holos-int8-scene.wav) |
| Holos INT8, CUDA session creation | Failed with model IR 10, runtime maximum IR 8 | Native ONNX Runtime 1.11 diagnostic |
| Mova Q4, legacy CUDA generator | 25/25 layers offloaded; 8.69 generated tokens/s | [llama.cpp log](mova-cli.log), [decoded sample report](mova-legacy-cuda-sample.json) |
| Mixed-engine Studio audiobook | 5 clips across 2 chapters, 10.97 s narration, 13.64 s total synthesis | [Studio test](studio-smoke.json), [M4B](studio-book.m4b), [chapter metadata](studio-m4b-metadata.json) |

Holos was tested using three voices from the pinned CC0 voice pack (Morkon/holos-voices-uk-cc0, revision 0cb7c4ede75a251b2983d5848ed6b51f128c78a1), with the Ukrainian stress dictionary and IPA frontend. It is an optional CPU engine. Its tested speed makes it a poor choice for sustained high-throughput audiobook rendering on this Nano.

The official Mova Python package depends on a newer llama.cpp build that fails with the Nano's default GCC 7.5. The gated model files downloaded successfully. The [legacy Maxwell-compatible llama.cpp b5050](https://github.com/kreier/llama.cpp-jetson.nano) accepts the Qwen2 GGUF and actually executes it on CUDA. Its first initialization required several minutes of kernel compilation, and the NeuCodec decoder requires 50 speech codes per generated second of audio. The measured 8.69 tokens/s limits the backbone to approximately 0.17× real time before decoding. The reference prompt evaluation took 3.51 s, 139 generation steps took 16.0 s, and the CPU NeuCodec decoder took 2.34 s to produce 2.78 s of PCM. The generation reached the 140-code limit without an end token. Listen to the [experimental sample](mova-legacy-cuda-sample.wav). The decoder also failed on the legacy CUDA ONNX Runtime because it requires model IR 10. This adapter uses a different sampler than official Mova and is an experimental compatibility path.

The Studio defaults to the existing adapted liltts CUDA graph. The production service exposes live PCM through /api/speech/stream; the frontend receives separate completed clips for audio review. See the [API documentation](../../bot/README.md#live-cuda-speech-api).

## Rockchip RK3588 preparation

[Luna1 Voice](https://github.com/Luna-Inference/luna1-voice) demonstrates a split Piper architecture, and [rkvoice-stream](https://github.com/suharvest/rkvoice-stream) provides additional Rockchip streaming references. Their reported performance is specific to their boards and models. Our conversion uses our actual Ukrainian Piper voices, splitting the trained ONNX graph after its speaker-conditioned pre-convolution.

| Voice | Desktop streaming vs original waveform correlation | RKNN simulator vs ONNX decoder correlation |
|---|---:|---:|
| Ukrainian Lada x-low | 0.99999999999957 | 0.999927 |
| Ukrainian Medium (multi-speaker) | 0.99999999999977 | 0.999978 |

The dynamic split produced exactly the same samples as the original ONNX graph on the deterministic test input. The final streaming decoder uses 30 latent frames, 8 frames of left/right context and 14-frame steps. The retained PCM steps contain 3,584 samples (224 ms at 16 kHz or 163 ms at 22.05 kHz). Both decoders compiled for RK3588 using RKNN Toolkit2 2.5.0 and each produced a 3.72 MB RKNN file. Simulator test output length was 7,680 samples with maximum absolute error below 0.000068.

The initial 128-frame decoder compiled, and its simulator passed, but the compiler reported register field width overflow at that window size. The 30-frame builds eliminated those overflow messages. Each final build still emits an "Unkown op target: 0" diagnostic while successfully exporting and simulating. The physical RK3588 test must confirm operator placement, real NPU load, latency, throughput and thermal behavior.

- [ONNX sliding-window validation](piper-split-30.json)
- [RKNN compile and simulator report](piper-rknn-final.json) and [full log](piper-rknn-final.log)
- [Piper CPU split streaming preview](piper-split-preview.wav)
- [Graph preparation](../../src/prepare/prepare_piper_npu.py), [RKNN compiler script](../../src/prepare/compile_piper_rknn.py), [streaming runtime](../../src/engines/rk_piper.py)

Prepared weights are stored under the local cache in .cache/models/piper-split/uk_UA-lada-x_low/ and .cache/models/piper-split/uk_UA-ukrainian_tts-medium/. The decoder-30.rknn files target RK3588. The encoder.onnx files run through ONNX Runtime and decoder.onnx provides a dynamic decoder for sub-window utterances.

## Existing audiobook tools

| Project | Revision | Validation |
|---|---|---|
| [Folivox](https://github.com/vatavale/folivox) | 8e88dc1 | 21 reader, markup and multi-voice tests passed |
| [Audiobooker](https://github.com/draca-glitch/Audiobooker) | a42f4d5 | 21 EPUB and parser tests passed with UTF-8 enabled |
| [AI Storyteller](https://github.com/Ahmad1765/ai-storyteller) | bafea4d | 9 English attribution checks passed; Ukrainian em-dash dialogue remained unattributed |
| [Kenkui](https://github.com/D1zzl3D0p/kenkui) | e45039e | 57 EPUB and dialogue-tag tests passed in Linux; its package requires POSIX file locking |
| [ebook2audiobook](https://github.com/DrewThomasson/ebook2audiobook) | 4a9fa81 | Reviewed EPUB normalization, chapter conversion and FFmpeg metadata/export pipeline |

These project tests establish useful book and dialogue processing behavior. Their neural TTS backends require separate hardware validation. The useful patterns are book spine preservation, persistent character profiles, reviewed speaker assignments, chapter-level checkpoints and chapter metadata. Our own Studio currently uses a small Ukrainian-aware dialogue heuristic and lets the administrator correct each assignment.

## Studio verification and next deployment

The deployed [Studio](http://192.168.1.153:8098/studio) contains the Зимовий вечір · Studio demo project. The EPUB spine order, author, two suggested characters, Holos and CUDA clips, preview WAV and M4B chapter timestamps were verified on the device. [Restart, queue ETA, cancellation/retry and export invalidation](studio-final-check.json) passed afterward. Both [desktop](studio-desktop.png) and [mobile](studio-mobile.png) passed the browser checks with no JavaScript errors or horizontal overflow. Telegram polling and the synthesis worker were online after deployment.

When the Orange Pi is connected, first validate the prepared NPU models on the board through `src/engines/rk_piper.py`. Measure the text encoder and NPU decoder individually, especially the first chunk, CPU and NPU temperature and the entire narration. Then register the board with the Rust coordinator as a separate worker for independent clips. Keep the Jetson serving low-latency CUDA liltts and Telegram. Device-aware leases and routing, contextual character inference, scene ambience/music and sound-effect tracks are remaining implementation stages.
