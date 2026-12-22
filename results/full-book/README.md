# Фарбований Лис — complete audiobook

The [Studio project](http://192.168.1.153:8098/studio?project=3ac84298bc54483e88a9a9fa814ea715) contains the entire tale by Іван Франко, first published in 1898. The [source transcription](source.txt) came from [Wikisource's 1956 edition](https://uk.wikisource.org/wiki/%D0%A2%D0%B2%D0%BE%D1%80%D0%B8%20%28%D0%A4%D1%80%D0%B0%D0%BD%D0%BA%D0%BE%2C%201956%E2%80%931962%29/7/%D0%A4%D0%B0%D1%80%D0%B1%D0%BE%D0%B2%D0%B0%D0%BD%D0%B8%D0%B9%20%D0%9B%D0%B8%D1%81). The 47 paragraphs and 12,758 characters were verified against all 68 rendered clip texts after whitespace normalization.

| Measurement | Result |
|---|---:|
| Completed speech clips | 68/68 |
| Cast roles | 9 |
| Original speech duration | 17m 52s |
| Finished audiobook | 18m 26s |
| Parallel render wall time | 157.3 s |
| Total engine synthesis time | 138.0 s |
| Audiobook export wall time | approximately 43 s |
| Automatic spot effects | 10 |
| Output | AAC, 24 kHz mono, M4B, 9.1 MB |

| Device | Engine | Clips | Speech duration | Synthesis time |
|---|---|---:|---:|---:|
| Jetson Nano | liltts CUDA | 16 | 65.5 s | 12.3 s |
| Orange Pi CM5 | Piper Medium RK3588 NPU decoder and CPU encoder | 52 | 1,007.0 s | 125.7 s |

The [render timeline](render-timeline.json) records concurrent rendering on both lanes at three six-second sampling intervals. CM5 NPU load was observed during both RKLLM analysis and speech synthesis. The CM5 analysis used Qwen2.5 1.5B Instruct W8A8 on the RK3588 and attributed 15 of 18 dialogue groups with model output. Ukrainian speech-tag rules and dialogue turns supplied the remaining direction. Five clips were reviewed manually for two mistaken speaker attributions and delivery choices. The [review record](review.json) and [final project](completed.json) retain those decisions. The final cast uses five hardware-backed voice profiles, shared by nine roles.

Audiobooker mixed 60 clips in the first bounded batch and eight in the second, selecting pauses from its context-sensitive gap function. It applied the instrumental bed, four types of ambient scene and ten one-shot effects. The [asset manifest](sound-sources.json) documents the public-domain recordings and original procedural assets. Piper voices use neutral synthesis, while liltts voices use the selected expressive styles.

- [Listen or download the completed M4B](Фарбований%20Лис.m4b)
- [FFprobe metadata](ffprobe.json)
- [Desktop Studio screenshot](studio-desktop.png)
- [Browser verification](browser-verification.json)

The complete M4B decoded without FFmpeg errors. Desktop and mobile Chrome tests verified playback, seeking to the final 25 seconds, and download without JavaScript errors or horizontal overflow. The local file matched the exported file's SHA-256 hash `e087f103711dbdc30129fd746483f024cc505ff7e3cfe9a18d1d36ccf48dc816`.
