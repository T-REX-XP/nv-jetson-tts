# Ukrainian voices — physical device comparison

The same [original passage from Фарбований Лис](text.txt) was synthesized on the Jetson Nano and Orange Pi CM5. The [six-voice Studio audition](http://192.168.1.153:8098/studio?project=33e27c1ffa81419cbe4156e1a12ed283) and [live speech Sandbox](http://192.168.1.153:8098/sandbox) are available on the local network.

| Model / backend | Voice | Speech | Synthesis time | × real time |
|---|---|---:|---:|---:|
| liltts · Jetson CUDA | Boyd | 13.73 s | 2.29 s | 5.99× |
| liltts · Jetson CUDA | Siren | 14.30 s | 1.91 s | 7.50× |
| HolosTTS INT8 · Jetson CPU | Baritone | 17.45 s | 26.09 s | 0.67× |
| Supertonic 3 · CM5 NPU, FP16, 8 steps | M1 | 16.05 s | 7.95 s | 2.02× |
| Supertonic 3 · CM5 NPU, FP16, 8 steps | M2 | 15.70 s | 8.15 s | 1.93× |
| Supertonic 3 · CM5 NPU, FP16, 8 steps | F1 | 16.02 s | 8.51 s | 1.88× |
| Supertonic 3 · CM5 CPU, FP32, 8 steps | M1 | 16.19 s | 10.83 s | 1.50× |
| GrainSpeech · CM5 native NEON CPU | Сергій | 13.79 s | 1.01 s | 13.63× |
| GrainSpeech · CM5 native NEON CPU | Тетяна | 14.97 s | 1.04 s | 14.41× |
| GrainSpeech · CM5 native NEON CPU | Микита | 17.32 s | 1.19 s | 14.50× |
| GrainSpeech · CM5 native NEON CPU | Олекса | 16.25 s | 1.13 s | 14.41× |

Supertonic NPU M1 consumed 4.44 CPU-seconds and reached 52% sampled NPU core utilization. The FP32 CPU run consumed 25.18 CPU-seconds, about 5.7 times as much. Peak observed device temperatures were 37°C for that NPU run and 53.6°C for the CPU run. These are individual runs, with different initial temperatures and no thermal isolation. GrainSpeech delivered 27–34 PCM blocks for the passage, starting in 58–83 ms including voice loading. These measurements establish runtime performance and streaming functionality. Listen to the samples to judge pronunciation, naturalness and narration quality.

## Audition samples

- [Supertonic NPU M1](supertonic-npu-m1.wav) · [M2](supertonic-npu-m2.wav) · [F1](supertonic-npu-f1.wav)
- [GrainSpeech Сергій](grain-uk-serhiy.wav) · [Тетяна](grain-uk-tetiana.wav) · [Микита](grain-uk-mykyta.wav) · [Олекса](grain-uk-oleksa.wav)
- [liltts Boyd CUDA](liltts-gpu-boyd.wav) · [Siren CUDA](liltts-gpu-siren.wav) · [Holos baritone](holos-int8-male-baritone-mature-warm.wav)
- [Supertonic CPU M1](supertonic-cpu-m1.wav)

## Candidate selection and deployment

- [Supertonic 3](https://huggingface.co/Supertone/supertonic-3) revision `3cadd1ee6394adea1bd021217a0e650ede09a323` has 99M parameters, ten preset voices, Ukrainian language support and inline expression tags. The [static RK3588 artifact set](https://huggingface.co/Sail2Dream/supertonic-rknn-rk3588) revision `cb7c3b6ad3f8f77b560aa066d48998828f4613d9` runs with our RKNN 2.5.0 runtime. The prepared 64, 128 and 256 shape buckets select the smallest model that can accommodate the utterance. This is sentence-level output streaming from a non-autoregressive model.
- [TalkToMe](https://github.com/d4rkmen/talktome) revision `3176e0194f1b7a58c067439642dbdfa9f3c15b44` supplies the GrainSpeech runtime, Ukrainian stress-aware frontend and four 4.79 MB Ukrainian voice bundles. Its vocoder genuinely streams blocks. The headless bridge exposes these voices without the GUI or an audio device.
- [rkvoice-stream](https://github.com/suharvest/rkvoice-stream) revision `2a30410` was evaluated as a runtime reference. Kokoro, the available bilingual Matcha weights and [MOSS-TTS-Nano](https://github.com/OpenMOSS/MOSS-TTS-Nano) lack official Ukrainian support. Standard Qwen3-TTS also lacks a Ukrainian language ID, although [a Ukrainian 0.6B fine-tune](https://huggingface.co/aloudreader/qwen3-tts-0.6b-uk-styles) is a future expressive voice-cloning candidate. Mova remains an experimental slower-than-realtime option on legacy Jetson CUDA.

All eleven enabled backends passed [live PCM-to-final-WAV parity](stream-verification.json). The Sandbox [browser test](browser-verification.json) compared CUDA and Supertonic NPU and played a GrainSpeech stream. The [Studio audition](studio-audition.json) rendered six complete clips across the two devices, and [browser checks](studio-browser.json) exercised NPU and GrainSpeech clip playback. New books automatically prefer Supertonic NPU narration when that engine is online. The previous full audiobook remains available for comparison.
