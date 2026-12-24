# Proposal: lilTTS prosody controls (reference-sandbox parity)

## Why

The reference sandbox (tts.skravchenko.dev, screenshot provided by the user)
exposes prosody controls our pipeline lacks, all drivable through tensors our
ONNX contract already has (tokens/stress/voice/speed/pitch_shift/pitch_range/
style/style_strength/style_weights):

- inline `[speed=0.7]…[/speed]` word-span tempo tags,
- a 12-emotion mixer with weighted (incl. negative) mixing + emotion strength,
- global tempo slider, manual ´ stress-mark insertion, voice gender toggle,
- example presets (homographs, laughter, numbers…).

## What changes (semantics being extracted from the reference bundle by the
## gap-analysis child — see sandbox-ref/gaps.md "Prosody controls")

1. **Bridge**: parse inline prosody tags in input text (exact syntax per the
   reference extraction), strip them before phonemize, drive per-span
   speed/style tensors; expose emotion mixing (style_weights) + style_strength
   + speed through job prefs with env defaults.
2. **Studio/Voice lab UI**: prosody toolbar in the clip inspector (´ stress
   button at cursor, speed-tag button for the selection, emotion mixer with
   weights + strength + tempo sliders); example presets as fixtures.
3. **Prefs/schema**: additive fields only (emotion_mix, emotion_strength,
   inline tags in text) — existing jobs unchanged.

Exact semantics pending the reference extraction (child task in flight);
implementation starts when it lands.
