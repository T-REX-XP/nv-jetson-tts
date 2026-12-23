"""Authenticated mova-tts HTTP sidecar for the Orange Pi CM5 (RK3588 CPU batch lane).

Wraps the prescribed mova-tts package (llama.cpp computes the logits, the package
samples exactly like Hugging Face generate() and decodes with the NeuCodec ONNX
decoder) behind /health and a streaming /render endpoint. The event protocol is
the NDJSON shape the CM5 worker already streams to the coordinator, so the
worker's engine client can proxy the sidecar without a new protocol.

Models stay out of the image: MOVA_GGUF points at the pinned GGUF and the
NeuCodec decoder resolves from the Hugging Face cache under HF_HOME, both
prepared on the volume by scripts/prepare-cm5-mova.sh (HF_HUB_OFFLINE=1).
"""
import argparse
import base64
import hmac
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np

SAMPLE_RATE = 24_000  # mova-tts output, see the model card


class Synthesizer:
    """One resident mova-tts model; renders serialize on its lock."""

    def __init__(self, gguf, threads):
        from mova_tts import MovaTTS

        self.gguf, self.threads = gguf, threads
        self.lock = threading.Lock()
        self.started = time.time()
        self.tts = MovaTTS(model=str(gguf), device="cpu", threads=threads)

    def health(self):
        from mova_tts import presets

        return {"ok": True, "engine": "mova-tts", "presets": presets(), "threads": self.threads,
                "sample_rate": SAMPLE_RATE, "model": os.path.basename(str(self.gguf)),
                "uptime_seconds": int(time.time() - self.started), "busy": self.lock.locked()}

    def render(self, text, voice):
        """Yield NDJSON events: audio chunks, then one done event."""
        from mova_tts import preset

        speaker = preset(voice)
        started = time.monotonic()
        samples = 0
        for chunk in self.tts.stream(text, speaker):
            if not chunk.size or not np.isfinite(chunk).all():
                raise RuntimeError("Invalid audio chunk")
            pcm = (np.clip(chunk, -1, 1) * 32767).astype("<i2").tobytes()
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
            if not isinstance(text, str) or not text.strip() or len(text) > 200000:
                raise ValueError("Invalid text")
            if voice not in synth.health()["presets"]:
                raise ValueError("Unknown voice preset")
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
    parser.add_argument("--bind", default=os.environ.get("MOVA_BIND", "127.0.0.1:8300"))
    parser.add_argument("--gguf", default=os.environ.get("MOVA_GGUF", "/var/lib/mova/mova-tts-Q8_0.gguf"))
    parser.add_argument("--threads", type=int, default=int(os.environ.get("MOVA_THREADS", "0")))
    args = parser.parse_args()
    token = os.environ.get("MOVA_TTS_TOKEN", "")
    if len(token) < 32:
        raise SystemExit("Set MOVA_TTS_TOKEN to a random secret of at least 32 characters")
    threads = args.threads or max((os.cpu_count() or 2) // 2, 1)
    synth = Synthesizer(args.gguf, threads)
    host, port = args.bind.rsplit(":", 1)
    server = ThreadingHTTPServer((host, int(port)), Handler)
    server.synth = synth
    server.token = token
    print("mova-tts sidecar ready", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        synth.tts.close()


if __name__ == "__main__":
    main()
