# Фарбований Лис — Supertonic 3 and liltts CUDA

[Open the complete Studio project](http://192.168.1.153:8098/studio?project=6d2fb7e136734960a3a45123e7133ea1) or [download the 18:33 M4B audiobook](Фарбований%20Лис%20-%20Supertonic.m4b).

The production preserves all 68 speech clips from the original book, including 47 narrator clips synthesized with the corrected Supertonic 3 hybrid engine and 21 character clips from Jetson liltts CUDA. Automatic character assignments, per-role voice and speed, emotional styles, music, ambient tracks and ten sound effects are recorded in [the completed project](completed.json). Both boards processed clips concurrently in the original render.

The completed file is AAC mono at 24 kHz with the chapter metadata. The 47 narrator clips were checked with a local Ukrainian Whisper model. All contained recognized speech, with 240 word errors against 1,939 reference words (12.4% WER including recognition and orthography differences). See [the recognition report](narration-qa.json).

This edition completed before the new Supertonic lexical stress dictionary was activated. The dictionary is available for future synthesis and Studio re-renders. See [the pronunciation samples](../quality-ukrainian/stress/report.json).

The [diagnostic logs](diagnosis/stage-comparison.log) document the faulty full-NPU vector estimator and the correction. The current book uses the matching FP32 CPU estimator together with the verified NPU duration predictor, text encoder and vocoder.
