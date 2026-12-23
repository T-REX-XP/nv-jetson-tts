"""Sentence and fixed-window PCM streaming for the prepared Piper ONNX/RKNN split."""

import argparse
import json
import sys
import time
import wave
from pathlib import Path

import numpy as np
import onnxruntime as ort

try:
    from piper_tts import PiperConfig, PiperVoice
except ImportError:
    # piper-tts is excluded from the worker image for now (size); Piper
    # engines skip with a clear log line until it is re-added.
    PiperConfig = PiperVoice = None


class StreamingPiper:
    def __init__(self, encoder, decoder, config, short_decoder=None, window=30, context=8, threads=2):
        if PiperVoice is None:
            raise RuntimeError("piper-tts is not installed; Piper engines are unavailable")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        opts.inter_op_num_threads = 1
        opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.encoder = ort.InferenceSession(str(encoder), opts, providers=["CPUExecutionProvider"])
        self.voice = PiperVoice(session=self.encoder, config=PiperConfig.from_dict(json.loads(config.read_text(encoding="utf-8"))))
        self.config = self.voice.config
        self.rate = self.config.sample_rate
        self.window, self.context = window, context
        self.hop = 256  # Verified for these two exported Ukrainian Piper models.
        self.rknn = None
        self.short = (ort.InferenceSession(str(short_decoder), opts, providers=["CPUExecutionProvider"])
                      if short_decoder else None)
        if decoder.suffix == ".rknn":
            from rknnlite.api import RKNNLite

            self.rknn = RKNNLite()
            if self.rknn.load_rknn(str(decoder)) != 0:
                raise RuntimeError("Cannot load RKNN decoder")
            if self.rknn.init_runtime(core_mask=RKNNLite.NPU_CORE_AUTO) != 0:
                self.rknn.release()
                raise RuntimeError("Cannot initialize the RK3588 NPU")
            self.decode = lambda block: self.rknn.inference(inputs=[block], data_format=["nchw"])[0].reshape(-1)
        else:
            session = ort.InferenceSession(str(decoder), opts, providers=["CPUExecutionProvider"])
            name = session.get_inputs()[0].name
            expected = session.get_inputs()[0].shape
            if expected != [1, 256, window]:
                raise ValueError(f"Decoder has shape {expected}, expected [1, 256, {window}]")
            self.decode = lambda block: session.run(None, {name: block})[0].reshape(-1)

    def close(self):
        if self.rknn is not None:
            self.rknn.release()

    def stream(self, text, speaker=0, speed=1.0, deterministic=False):
        input_names = {item.name for item in self.encoder.get_inputs()}
        for phonemes in self.voice.phonemize(text.lower()):
            ids = self.voice.phonemes_to_ids(phonemes)
            if not ids:
                continue
            scales = [0.0 if deterministic else self.config.noise_scale,
                      self.config.length_scale / speed,
                      0.0 if deterministic else self.config.noise_w_scale]
            inputs = {"input": np.asarray([ids], np.int64),
                      "input_lengths": np.asarray([len(ids)], np.int64),
                      "scales": np.asarray(scales, np.float32)}
            if "sid" in input_names:
                inputs["sid"] = np.asarray([speaker], np.int64)
            latent = self.encoder.run(None, inputs)[0]
            frames = latent.shape[2]
            if frames < self.window:
                if self.short is None:
                    raise ValueError("Short utterance requires the optional dynamic decoder")
                yield self.short.run(None, {self.short.get_inputs()[0].name: latent})[0].reshape(-1)
                continue
            for start in range(0, frames, self.window - 2 * self.context):
                end = min(start + self.window - 2 * self.context, frames)
                offset = min(max(0, start - self.context), frames - self.window)
                block = np.ascontiguousarray(latent[:, :, offset:offset + self.window])
                audio = self.decode(block)
                if audio.size != self.window * self.hop or not np.isfinite(audio).all():
                    raise RuntimeError("Decoder returned unexpected PCM")
                yield audio[(start-offset)*self.hop:(end-offset)*self.hop]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--encoder", type=Path, required=True)
    parser.add_argument("--decoder", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--short-decoder", type=Path)
    parser.add_argument("--window", type=int, default=30)
    parser.add_argument("--context", type=int, default=8)
    parser.add_argument("--speaker", type=int, default=0)
    parser.add_argument("--speed", type=float, default=1.0)
    parser.add_argument("--text")
    parser.add_argument("--wav", type=Path, help="Write WAV to disk instead of raw signed 16-bit PCM on stdout")
    parser.add_argument("--deterministic", action="store_true")
    args = parser.parse_args()
    if not 0 < args.context * 2 < args.window or not 0.5 <= args.speed <= 2:
        parser.error("invalid window, context or speed")
    text = args.text if args.text is not None else sys.stdin.read()
    engine = StreamingPiper(args.encoder, args.decoder, args.config, args.short_decoder, args.window, args.context)
    wav = wave.open(str(args.wav), "wb") if args.wav else None
    try:
        if wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(engine.rate)
        start = time.monotonic()
        first = None
        samples = 0
        for chunk in engine.stream(text, args.speaker, args.speed, args.deterministic):
            pcm = (np.clip(chunk, -1.0, 1.0) * 32767).astype("<i2").tobytes()
            if first is None:
                first = time.monotonic() - start
            if wav:
                wav.writeframesraw(pcm)
            else:
                sys.stdout.buffer.write(pcm)
                sys.stdout.buffer.flush()
            samples += len(chunk)
        print(json.dumps({"sample_rate": engine.rate, "first_audio_seconds": first,
                          "audio_seconds": samples / engine.rate, "seconds": time.monotonic() - start,
                          "decoder_backend": "RKNN NPU" if engine.rknn is not None else "ONNX CPU"}), file=sys.stderr)
    finally:
        if wav:
            wav.close()
        engine.close()


if __name__ == "__main__":
    main()
