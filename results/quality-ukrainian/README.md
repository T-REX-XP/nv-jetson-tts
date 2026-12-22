# Ukrainian voices — physical device comparison

## Supertonic correction

Listening feedback revealed that the original fully converted RKNN Supertonic models produced noise in place of speech. Local Ukrainian Whisper recognition independently confirmed this. The measured timings of those original NPU runs therefore do not establish usable TTS performance. Layer-by-layer comparison isolated the corrupted vector estimator (first-step cosine similarity approximately 0.06 with identical inputs). Duration prediction and text encoding matched the ONNX reference, and the NPU vocoder matched the CPU vocoder at 0.99984 waveform correlation from the same valid latent.

The deployed `supertonic-rknn-v3` mode now runs the original FP32 estimator on the CPU, and runs its duration predictor, text encoder and vocoder on RK3588 NPU. The corrected [M1 sample](supertonic-hybrid-m1.wav) is intelligible speech, with the [local ASR transcript](supertonic-hybrid-asr.json) recovering the passage. The second published split-CFG RKNN conversion also failed numerical parity and was excluded. The [corrected Studio M1](supertonic-hybrid-m1-studio.wav) and [F1](supertonic-hybrid-f1-studio.wav) clips are the available auditions.

The [ukrainian-word-stress](https://github.com/lang-uk/ukrainian-word-stress) dictionary is installed on the CM5 and applies to both Supertonic modes. It adds combining acute accents to unambiguous forms and preserves accents provided by the author. Lexical homographs can be marked explicitly. Listen to the [stress pairs](stress/stress-pairs.wav), the [same passage without and with dictionary marks](stress/plain-vs-stressed.wav) and the [deployed engine sample](holos-accelerator/supertonic-stress-live.wav). The [token report](stress/report.json) records the distinct accent inputs. Pronunciation of contextual homographs still requires review.

The [Holos accelerator report](holos-accelerator/README.md) documents the Jetson CUDA streaming decoder and verified NPU acoustic/CPU vocoder split on the CM5.

The same [original passage from Фарбований Лис](text.txt) was synthesized on the Jetson Nano and Orange Pi CM5. The [six-voice Studio audition](http://192.168.1.153:8098/studio?project=33e27c1ffa81419cbe4156e1a12ed283) and [live speech Sandbox](http://192.168.1.153:8098/sandbox) are available on the local network.

| Model / backend | Voice | Speech | Synthesis time | × real time |
|---|---|---:|---:|---:|
| liltts · Jetson CUDA | Boyd | 13.73 s | 2.29 s | 5.99× |
| liltts · Jetson CUDA | Siren | 14.30 s | 1.91 s | 7.50× |
| HolosTTS INT8 · Jetson CPU | Baritone | 17.45 s | 26.09 s | 0.67× |
| Supertonic 3 · corrected CM5 hybrid | M1 | 16.05 s | 11.41 s | 1.41× including cold load |
| Supertonic 3 · original faulty all-NPU conversion | M1/M2/F1 | invalid speech | 7.95–8.51 s | — |
| Supertonic 3 · CM5 CPU, FP32, 8 steps | M1 | 16.19 s | 10.83 s | 1.50× |
| GrainSpeech · CM5 native NEON CPU | Сергій | 13.79 s | 1.01 s | 13.63× |
| GrainSpeech · CM5 native NEON CPU | Тетяна | 14.97 s | 1.04 s | 14.41× |
| GrainSpeech · CM5 native NEON CPU | Микита | 17.32 s | 1.19 s | 14.50× |
| GrainSpeech · CM5 native NEON CPU | Олекса | 16.25 s | 1.13 s | 14.41× |

GrainSpeech delivered 27–34 PCM blocks for the passage, starting in 58–83 ms including voice loading. The original NPU logs remain available for investigating the failed estimator. Listen to the corrected samples to judge pronunciation, naturalness and narration quality.

## Audition samples

- [Supertonic hybrid M1](supertonic-hybrid-m1-studio.wav) · [F1](supertonic-hybrid-f1-studio.wav)
- [GrainSpeech Сергій](grain-uk-serhiy.wav) · [Тетяна](grain-uk-tetiana.wav) · [Микита](grain-uk-mykyta.wav) · [Олекса](grain-uk-oleksa.wav)
- [liltts Boyd CUDA](liltts-gpu-boyd.wav) · [Siren CUDA](liltts-gpu-siren.wav) · [Holos baritone](holos-int8-male-baritone-mature-warm.wav)
- [Supertonic CPU M1](supertonic-cpu-m1.wav)

## Candidate selection and deployment

- [Supertonic 3](https://huggingface.co/Supertone/supertonic-3) revision `3cadd1ee6394adea1bd021217a0e650ede09a323` has 99M parameters, ten preset voices, Ukrainian language support and inline expression tags. The [static RK3588 artifact set](https://huggingface.co/Sail2Dream/supertonic-rknn-rk3588) revision `cb7c3b6ad3f8f77b560aa066d48998828f4613d9` runs with our RKNN 2.5.0 runtime. The prepared 64, 128 and 256 shape buckets select the smallest model that can accommodate the utterance. This is sentence-level output streaming from a non-autoregressive model.
- [TalkToMe](https://github.com/d4rkmen/talktome) revision `3176e0194f1b7a58c067439642dbdfa9f3c15b44` supplies the GrainSpeech runtime, Ukrainian stress-aware frontend and four 4.79 MB Ukrainian voice bundles. Its vocoder genuinely streams blocks. The headless bridge exposes these voices without the GUI or an audio device.
- [rkvoice-stream](https://github.com/suharvest/rkvoice-stream) revision `2a30410` was evaluated as a runtime reference. Kokoro, the available bilingual Matcha weights and [MOSS-TTS-Nano](https://github.com/OpenMOSS/MOSS-TTS-Nano) lack official Ukrainian support. Standard Qwen3-TTS also lacks a Ukrainian language ID, although [a Ukrainian 0.6B fine-tune](https://huggingface.co/aloudreader/qwen3-tts-0.6b-uk-styles) is a future expressive voice-cloning candidate. Mova remains an experimental slower-than-realtime option on legacy Jetson CUDA.

All eleven enabled backends passed [live PCM-to-final-WAV byte parity](stream-verification.json). Byte parity alone does not establish intelligibility, so the Supertonic correction also used ONNX tensor comparison and local ASR. The [corrected Studio audition](studio-audition-corrected.json) includes regenerated Supertonic M1 and F1 clips. New books can use the verified hybrid engine for narration and the liltts CUDA voices for expressive dialogue.
