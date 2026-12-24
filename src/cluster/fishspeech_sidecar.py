"""Authenticated fish-speech HTTP sidecar for the Orange Pi CM5 (RK3588 CPU batch lane).

Wraps the upstream fish-speech v1.5.0 inference code (dual-AR LLaMA text ->
semantic codes + firefly-gan VQGAN decode) behind /health and a streaming
/render endpoint. The event protocol is the NDJSON shape the CM5 worker already
streams to the coordinator, so the worker's engine client can proxy the sidecar
without a new protocol. Output is 44100 Hz.

Hard-won spike constraints this sidecar respects (results/fishspeech/,
src/benchmarks/fishspeech_rtf_cm5.py):

- fp32 only: bf16 is emulated on the RK3588 CPU and pathological (RTF ~430).
- 4 threads: the 4 Cortex-A76 big cores; 8 mixed threads with A55 stragglers
  measured 1.7x slower.
- VQGAN decode is chunked at 256 tokens: full-block decode OOMs the 8 GB board.
- A real reference voice prompt is REQUIRED: random timbre is unreliable for
  this fine-tune (emits im_end after ~6 tokens). The reference wav + transcript
  are staged by scripts/prepare-cm5-fishspeech.sh and VQGAN-encoded once at
  startup (per-voice setup, amortized across every render).
- Load order: the VQGAN loads FIRST (and encodes the reference prompt), then
  the LLaMA. The spike recorded the LLaMA dying silently when the VQGAN was
  loaded into the generation process after it, so the small model goes first.

Both models stay resident (~4-6 GB RSS estimated from the spike's per-stage
peaks: 4225 MB generation + ~600 MB VQGAN). Never run this sidecar loaded at
the same time as the mova sidecar (~4.8 GB) on the 8 GB CM5.

Models stay out of the repo: FISH_REPO points at the fish-speech v1.5.0
checkout and FISH_CHECKPOINT at the sha256-pinned merged weights, both prepared
on the host by scripts/prepare-cm5-fishspeech.sh. Diagnostics go to stderr
(loguru default) — stdout carries only the ready line, never protocol data.
"""
import argparse
import base64
import hmac
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np

SAMPLE_RATE = 44_100  # firefly-gan-vq-fsq-8x1024-21hz output, measured in the spike
DECODE_CHUNK = 256  # tokens (~12 s audio); full-block decode OOMs the 8 GB board
MAX_TEXT_CHARS = 20_000  # at the measured RTF ~44 a larger cap is a multi-day render


class Synthesizer:
    """One resident fish-speech model pair; renders serialize on its lock."""

    def __init__(self, fish_repo, checkpoint, reference_wav, reference_text, voice,
                 threads, prompt_window_seconds, temperature, top_p,
                 repetition_penalty, chunk_length, seed):
        import gc

        import soundfile
        import torch
        import torchaudio

        sys.path.insert(0, str(fish_repo))
        from tools.vqgan.inference import load_model as load_vqgan

        self.checkpoint = Path(checkpoint)
        self.reference_wav = Path(reference_wav)
        self.threads = threads
        self.temperature = temperature
        self.top_p = top_p
        self.repetition_penalty = repetition_penalty
        self.chunk_length = chunk_length
        self.seed = seed
        self.lock = threading.Lock()
        self.started = time.time()
        torch.set_num_threads(threads)
        try:
            torch.set_num_interop_threads(1)
        except RuntimeError:
            pass

        # VQGAN first: encode the reference voice prompt once, then load the
        # LLaMA (see the module docstring for the spike's load-order lesson).
        vqgan_path = self.checkpoint / "firefly-gan-vq-fsq-8x1024-21hz-generator.pth"
        self.vqgan = load_vqgan("firefly_gan_vq", vqgan_path, device="cpu")
        sample_rate = int(self.vqgan.spec_transform.sample_rate)
        if sample_rate != SAMPLE_RATE:
            raise RuntimeError(f"Unexpected VQGAN sample rate {sample_rate}")
        self.prompts = {voice: self._encode_prompt(
            soundfile, torch, torchaudio, reference_wav, reference_text,
            prompt_window_seconds, sample_rate)}

        from tools.llama.generate import load_model as load_llama

        gc.collect()
        # fp32 only: bf16 is emulated and pathological on the RK3588 CPU.
        self.model, self.decode_one_token = load_llama(self.checkpoint, "cpu", torch.float32)
        with torch.device("cpu"):
            self.model.setup_caches(max_batch_size=1, max_seq_len=self.model.config.max_seq_len,
                                   dtype=next(self.model.parameters()).dtype)
        self.model.eval()

    def _encode_prompt(self, soundfile, torch, torchaudio, reference_wav, reference_text,
                       prompt_window_seconds, sample_rate):
        """VQGAN-encode the reference window once; returns (prompt_tokens, prompt_text).

        Mirrors the spike's encode stage: the first prompt_window_seconds of the
        reference wav, resampled to the VQGAN rate, and the proportional slice
        of the transcript as the prompt text."""
        data, sr = soundfile.read(str(reference_wav), dtype="float32", always_2d=True)
        audio = torch.from_numpy(data.T)
        if audio.shape[0] > 1:
            audio = audio.mean(0, keepdim=True)
        wav_seconds = audio.shape[1] / sr
        window = min(int(sr * prompt_window_seconds), audio.shape[1])
        window_seconds = window / sr
        audio_window = torchaudio.functional.resample(audio[:, :window], sr, sample_rate)
        audios = audio_window[None]
        lengths = torch.tensor([audios.shape[2]], dtype=torch.long)
        with torch.no_grad():
            indices = self.vqgan.encode(audios, lengths)[0][0]
        transcript = Path(reference_text).read_text(encoding="utf-8").strip()
        chars_for_window = max(20, round(len(transcript) * window_seconds / wav_seconds))
        return indices.cpu(), transcript[:chars_for_window]

    def health(self):
        return {"ok": True, "engine": "fish-speech-uk", "voices": list(self.prompts),
                "threads": self.threads, "sample_rate": SAMPLE_RATE,
                "model": os.path.basename(str(self.checkpoint)), "precision": "fp32",
                "reference": os.path.basename(str(self.reference_wav)),
                "uptime_seconds": int(time.time() - self.started), "busy": self.lock.locked()}

    def _decode(self, torch, block):
        """VQGAN-decode one (codebooks, tokens) block to float32 audio."""
        with torch.no_grad():
            fake_audios, _ = self.vqgan.decode(
                indices=block.long()[None],
                feature_lengths=torch.tensor([block.shape[1]], dtype=torch.long))
        audio = fake_audios[0, 0].float().cpu().numpy()
        if not audio.size or not np.isfinite(audio).all():
            raise RuntimeError("Invalid audio chunk")
        return audio

    def render(self, text, voice):
        """Yield NDJSON events: audio chunks, then one done event.

        Generation and decode interleave on the spike's global 256-token grid:
        every complete DECODE_CHUNK block is decoded as soon as it exists, so
        audio streams while the LLaMA keeps generating; the final partial block
        decodes when generation ends."""
        import torch
        from tools.llama.generate import generate_long

        prompt_tokens, prompt_text = self.prompts[voice]
        torch.manual_seed(self.seed)
        started = time.monotonic()
        samples = 0
        pending = None
        for response in generate_long(model=self.model, device="cpu",
                                      decode_one_token=self.decode_one_token, text=text,
                                      num_samples=1, max_new_tokens=0,
                                      top_p=self.top_p, repetition_penalty=self.repetition_penalty,
                                      temperature=self.temperature, compile=False,
                                      iterative_prompt=True, chunk_length=self.chunk_length,
                                      prompt_text=prompt_text, prompt_tokens=prompt_tokens):
            if response.action != "sample":
                continue
            codes = response.codes
            pending = codes if pending is None else torch.cat([pending, codes], dim=1)
            while pending.shape[1] >= DECODE_CHUNK:
                block, pending = pending[:, :DECODE_CHUNK], pending[:, DECODE_CHUNK:]
                pcm = (np.clip(self._decode(torch, block), -1, 1) * 32767).astype("<i2").tobytes()
                samples += len(pcm) // 2
                yield {"type": "audio", "pcm": base64.b64encode(pcm).decode()}
        if pending is not None and pending.shape[1]:
            pcm = (np.clip(self._decode(torch, pending), -1, 1) * 32767).astype("<i2").tobytes()
            samples += len(pcm) // 2
            yield {"type": "audio", "pcm": base64.b64encode(pcm).decode()}
        if not samples:
            raise RuntimeError("No audio produced")
        yield {"type": "done", "samples": samples, "synthesis_seconds": time.monotonic() - started}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def authorized(self):
        expected = "Bearer " + self.server.token
        if not hmac.compare_digest(self.headers.get("Authorization", ""), expected):
            self.send_error(403)
            return False
        return True

    def do_GET(self):
        if not self.authorized():
            return
        if self.path != "/health":
            self.send_error(404)
            return
        payload = json.dumps(self.server.synth.health()).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        if not self.authorized():
            return
        if self.path != "/render":
            self.send_error(404)
            return
        synth = self.server.synth
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 1_000_000:
                raise ValueError("Invalid request length")
            req = json.loads(self.rfile.read(length))
            text, voice = req["text"], req["voice"]
            if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT_CHARS:
                raise ValueError("Invalid text")
            if voice not in synth.health()["voices"]:
                raise ValueError("Unknown voice")
        except (ValueError, KeyError, TypeError):
            self.send_error(400)
            return
        if not synth.lock.acquire(blocking=False):
            self.send_error(409, "Sidecar busy")
            return
        try:
            self.connection.settimeout(60)
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("X-Audio-Sample-Rate", str(SAMPLE_RATE))
            self.end_headers()
            for event in synth.render(text, voice):
                self.wfile.write(json.dumps(event, separators=(",", ":")).encode() + b"\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except Exception as error:
            try:
                self.wfile.write(json.dumps({"type": "error", "message": str(error)[:300]}).encode() + b"\n")
                self.wfile.flush()
            except OSError:
                pass
        finally:
            synth.lock.release()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default=os.environ.get("FISH_BIND", "127.0.0.1:8310"))
    parser.add_argument("--fish-repo", type=Path,
                        default=Path(os.environ.get("FISH_REPO", "~/fish-speech")).expanduser(),
                        help="fish-speech v1.5.0 checkout (provides fish_speech/ and tools/)")
    parser.add_argument("--checkpoint", type=Path,
                        default=Path(os.environ.get("FISH_CHECKPOINT", "~/fish-models/ukrainian")).expanduser(),
                        help="checkpoint dir: config.json model.pth special_tokens.json "
                             "tokenizer.tiktoken firefly-gan-*.pth reference.wav reference.txt")
    parser.add_argument("--reference-wav", type=Path, default=None,
                        help="reference voice wav (default: <checkpoint>/reference.wav)")
    parser.add_argument("--reference-text", type=Path, default=None,
                        help="reference transcript (default: <checkpoint>/reference.txt)")
    parser.add_argument("--voice", default=os.environ.get("FISH_VOICE", "tetiana"),
                        help="voice id the reference prompt is served as")
    parser.add_argument("--threads", type=int, default=int(os.environ.get("FISH_THREADS", "4")),
                        help="torch threads (default: the 4 Cortex-A76 performance cores)")
    parser.add_argument("--prompt-window-seconds", type=float, default=10.0)
    parser.add_argument("--temperature", type=float, default=0.7)
    parser.add_argument("--top-p", type=float, default=0.7)
    parser.add_argument("--repetition-penalty", type=float, default=1.2)
    parser.add_argument("--chunk-length", type=int, default=100)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    token = os.environ.get("FISH_TTS_TOKEN", "")
    if len(token) < 32:
        raise SystemExit("Set FISH_TTS_TOKEN to a random secret of at least 32 characters")
    reference_wav = args.reference_wav or args.checkpoint / "reference.wav"
    reference_text = args.reference_text or args.checkpoint / "reference.txt"
    synth = Synthesizer(args.fish_repo, args.checkpoint, reference_wav, reference_text,
                        args.voice, args.threads, args.prompt_window_seconds,
                        args.temperature, args.top_p, args.repetition_penalty,
                        args.chunk_length, args.seed)
    host, port = args.bind.rsplit(":", 1)
    server = ThreadingHTTPServer((host, int(port)), Handler)
    server.synth = synth
    server.token = token
    print("fish-speech sidecar ready", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
