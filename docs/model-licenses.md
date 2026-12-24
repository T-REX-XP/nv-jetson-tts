# Model licenses and voice consent

The code in this repository is [MIT](../LICENSE), but models, voices,
dictionaries and datasets downloaded by `src/prepare/` and `scripts/` keep
their **own upstream licenses**. Check them before redistributing synthesized
audio.

| Asset | Upstream | License / note |
| --- | --- | --- |
| liltts checkpoints + code | [skypro1111/liltts](https://github.com/skypro1111/liltts) | See upstream repository |
| Piper voices (Lada, Ukrainian medium, Lessac) | [rhasspy/piper-voices](https://huggingface.co/rhasspy/piper-voices) | Voice-specific licenses on each model card |
| HolosTTS | [patriotyk/HolosTTS](https://github.com/patriotyk/HolosTTS) | Upstream states **some preset voices were used without their owners' consent** — do not distribute those voices' output |
| Supertonic 3 | [Supertone/supertonic-3](https://huggingface.co/Supertone/supertonic-3) | **OpenRAIL-M** |
| Supertonic RKNN conversion | [Sail2Dream/supertonic-rknn-rk3588](https://huggingface.co/Sail2Dream/supertonic-rknn-rk3588) | See upstream model card |
| GrainSpeech / TalkToMe voices | [d4rkmen/talktome](https://github.com/d4rkmen/talktome) | Voice provenance described upstream |
| mova-tts (GGUF) + mova-tts package | [Mikhailo/mova-tts](https://huggingface.co/Mikhailo/mova-tts) / [MykhailoMS/mova-tts](https://github.com/MykhailoMS/mova-tts) | **Apache-2.0** (fine-tune of Apache-2.0 NeuTTS-Air; vendored ipa-uk is MIT) |
| NeuCodec encoder/decoder | [neuphonic/neucodec](https://huggingface.co/neuphonic/neucodec) | **Apache-2.0**, gated repo (accept terms once) |
| mova-tts preset voices (tetiana, mykyta, oleksa, lada) | [OpenTTS datasets](https://huggingface.co/datasets/speech-uk/opentts-tetiana) | **Apache-2.0** (recordings of real speakers, published as OpenTTS) |
| fish-speech-1.5-ukrainian (merged checkpoint + VQGAN) | [skypro1111/fish-speech-1.5-ukrainian](https://huggingface.co/skypro1111/fish-speech-1.5-ukrainian) / [fishaudio/fish-speech](https://github.com/fishaudio/fish-speech) | **CC BY-NC-SA 4.0 — non-commercial only**: synthesized audio must not be used commercially; share-alike applies. Batch-lane engine `fish-speech-uk` (gate overridden 2026-12-24, measured RTF 44.04) |
| fish-speech-uk reference voice (tetiana clone prompt) | [OpenTTS datasets](https://huggingface.co/datasets/speech-uk/opentts-tetiana) via the mova-tts spike render | **Apache-2.0** recording; the clone is served only through the CC BY-NC-SA 4.0 model above |
| Ukrainian word-stress dictionary | [lang-uk/ukrainian-word-stress](https://github.com/lang-uk/ukrainian-word-stress) | See upstream repository |
| ipa-uk | [patriotyk/ipa-uk](https://github.com/patriotyk/ipa-uk) | See upstream repository |
| Audiobooker / AI Storyteller checkouts | linked from their upstream repos | Their own licenses apply to the demo scenes |
| Soundtrack assets built by `src/prepare/prepare_book_assets.py` | original/licensed sources | Manifest written to `book-assets/sources.json` |
| IBM Plex Sans (bundled woff2 in `bot/web/fonts/`) | IBM | SIL Open Font License 1.1 — see `bot/web/fonts/OFL.txt` |

## Practical rules

- Review the model and voice licenses **before distributing synthesized
  audiobooks** (also a rule in [SECURITY.md](../SECURITY.md)).
- When you add a new model in `src/prepare/`, record its license and revision
  here and in the relevant `results/` README.
- Personal data: the bot stores Telegram user IDs and job text only in the
  local SQLite database under `bot/data/` (git-ignored, retention-limited).
