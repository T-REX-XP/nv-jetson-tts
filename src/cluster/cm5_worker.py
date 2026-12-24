"""Authenticated Orange Pi streaming Piper worker, one persistent NPU slot."""

import argparse
import base64
import hmac
import io
import json
import os
import re
import threading
import time
import sys
import shutil
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import numpy as np
import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root

from src.books.book_production import direct_book, mix_book, MAX_ARCHIVE
from src.cluster.fishspeech_client import FISH_VOICES, FishSpeechSidecar
from src.cluster.mova_client import MOVA_VOICES, MovaSidecar
from src.engines.grainspeech_backend import GrainSpeech, VOICES as GRAIN_VOICES
from src.engines.holos_accelerated import HolosRknn, VOICES as HOLOS_VOICES
from src.engines.liltts_utterance import part_pause_ms
from src.engines.ukrainian_stress import normalize_tuning
from src.engines.rk_piper import StreamingPiper
from src.engines.supertonic_backend import Supertonic, VOICES as SUPERTONIC_VOICES


ENGINES = {"piper-rknn-lada": ("lada", {"lada": 0}),
           "piper-rknn-medium": ("medium", {"lada": 0, "mykyta": 1, "tetiana": 2})}


def parts(text, limit=240):
    """Bound each latent-encoder inference while preserving every spoken word."""
    for sentence in re.split(r"(?<=[.!?…])\s+|\n+", text.strip()):
        words = sentence.split()
        current = ""
        for word in words:
            if current and len(current) + len(word) + 1 > limit:
                yield current
                current = ""
            while len(word) > limit:
                yield word[:limit]
                word = word[limit:]
            if word:
                current = (current + " " + word).strip()
        if current:
            yield current


def request_pause_ms(engine, tuning):
    """Inter-part pause for one render request (openspec engine-tuning-ui 2.2).

    A tuning `part_pause_ms` overrides the env-derived default for this request;
    every other tuning key is ignored by the engines this worker hosts (the
    stress-chain keys belong to the lilTTS bridge, which the CM5 does not run).
    Unknown keys and invalid values never fail the request.
    """
    tuning = normalize_tuning(tuning)
    if "part_pause_ms" in tuning:
        return float(tuning["part_pause_ms"])
    return part_pause_ms(engine, os.environ.get("TTS_PART_PAUSE_MS"))


def telemetry():
    memory = psutil.virtual_memory()
    temperatures = {}
    for path in Path("/sys/class/thermal").glob("thermal_zone*"):
        try:
            temperatures[(path / "type").read_text().strip()] = int((path / "temp").read_text()) / 1000
        except (ValueError, OSError):
            pass
    try:
        npu = [int(x) for x in re.findall(r"Core\d+:\s*(\d+)%", Path("/sys/kernel/debug/rknpu/load").read_text())]
    except OSError:
        npu = []
    return {"ram_total_mib": memory.total // 1024**2, "ram_used_mib": memory.used // 1024**2,
            "npu_percent": npu, "temperatures_c": temperatures}


class Runtime:
    def __init__(self, models, reference, demo, allow_missing=False, verify_models=False):
        self.lock = threading.Lock()
        self.models = {}
        self.voices = {}
        self.started = time.time()
        self.demo = demo if (demo / "segments.json").is_file() and (reference / "audiobooker").is_dir() else None
        self.assets = Path("book-assets").resolve()
        self.cast_model = Path("cast-llm").resolve()
        self.production = (reference / "audiobooker").is_dir() and (self.assets / "sources.json").is_file()
        if (reference / "audiobooker").is_dir():
            sys.path.insert(0,str(reference.resolve()))
        for name, (directory, voices) in ENGINES.items():
            path = models / directory
            if allow_missing and not (path / "decoder-30.rknn").is_file():
                continue
            engine = None
            try:
                engine = StreamingPiper(path / "encoder.onnx", path / "decoder-30.rknn",
                                        next(path.glob("*.onnx.json")), path / "decoder.onnx")
                samples = list(engine.stream("Доброго ранку! Вітаємо вас із новим днем.", deterministic=True))
                if not samples or not np.isfinite(np.concatenate(samples)).all():
                    raise RuntimeError(f"Unable to warm {name}")
                self.models[name] = engine
                self.voices[name] = voices
            except Exception:
                if engine is not None:
                    engine.close()
                if not allow_missing:
                    raise
                print(f"Skipping unavailable model: {name}", flush=True)
        supertonic = models / "supertonic3"
        for name, npu in (("supertonic-rknn-v3", True), ("supertonic-cm5-v3", False)):
            if Supertonic.available(supertonic, npu):
                self.load_optional(name, lambda: Supertonic(supertonic, npu), SUPERTONIC_VOICES, verify_models, allow_missing)
        grain = models / "grainspeech"
        if GrainSpeech.available(grain):
            self.load_optional("grainspeech-cm5-native", lambda: GrainSpeech(grain), GRAIN_VOICES, verify_models, allow_missing)
        holos, research = models / "holos-rknn", Path(__file__).resolve().parents[2]
        if HolosRknn.available(holos, research):
            self.load_optional("holos-rknn-acoustic", lambda: HolosRknn(holos, research), HOLOS_VOICES, verify_models, allow_missing)
        mova_url = os.environ.get("TTS_MOVA_SIDECAR_URL", "http://127.0.0.1:8300")
        mova_token = os.environ.get("TTS_MOVA_TOKEN", "")
        if MovaSidecar.available(mova_url, mova_token):
            self.load_optional("mova-tts", lambda: MovaSidecar(mova_url, mova_token),
                               MOVA_VOICES, verify_models, allow_missing)
        else:
            print("Skipping mova-tts: sidecar not reachable", flush=True)
        fish_url = os.environ.get("TTS_FISH_SIDECAR_URL", "http://127.0.0.1:8310")
        fish_token = os.environ.get("TTS_FISH_TOKEN", "")
        if FishSpeechSidecar.available(fish_url, fish_token):
            # No verify render: at the measured RTF ~44 the prefill-dominated
            # first render blocks startup for ~10-20 min. The health probe is
            # the registration gate; the first real job pays the warm-up.
            self.load_optional("fish-speech-uk", lambda: FishSpeechSidecar(fish_url, fish_token),
                               FISH_VOICES, False, allow_missing)
        else:
            print("Skipping fish-speech-uk: sidecar not reachable", flush=True)

    def load_optional(self, name, factory, voices, verify, allow_missing):
        engine = None
        try:
            engine = factory()
            if verify:
                samples = list(engine.stream("Доброго ранку!", speaker=voices[0], speed=1.0))
                if not samples or not np.isfinite(np.concatenate(samples)).all():
                    raise RuntimeError("Model produced invalid audio")
                # Check the driver/model combination, then release warm-up contexts.
                # Each engine lazily opens them when its first real job starts.
                engine.close()
            self.models[name] = engine
            self.voices[name] = {voice: voice for voice in voices}
        except Exception as error:
            if engine is not None:
                engine.close()
            if not allow_missing:
                raise
            print(f"Skipping unavailable model {name}: {error}", flush=True)

    def health(self):
        return {"ready": True, "busy": self.lock.locked(), "node": "orange-pi-cm5",
                "engines": list(self.models), "uptime_seconds": int(time.time() - self.started),
                "hardware": telemetry(), "mix_demo": self.demo is not None,
                "book_production": self.production,
                "supertonic_ukrainian_stress": any(
                    isinstance(engine, Supertonic) and engine.stress is not None
                    for engine in self.models.values()),
                "supertonic_rknn_estimator": "cpu-fp32" if "supertonic-rknn-v3" in self.models else None}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def authorized(self):
        expected = "Bearer " + self.server.token
        allowed = self.client_address[0] in self.server.allowed
        if not allowed or not hmac.compare_digest(self.headers.get("Authorization", ""), expected):
            self.send_error(403)
            return False
        return True

    def do_GET(self):
        if not self.authorized():
            return
        if self.path != "/health":
            self.send_error(404)
            return
        payload = json.dumps(self.server.runtime.health()).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        if not self.authorized():
            return
        if self.path == "/mix-demo":
            return self.mix_demo()
        if self.path == "/direct-book":
            return self.direct_book()
        if self.path == "/mix-book":
            return self.mix_book()
        if self.path != "/render":
            self.send_error(404)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 1_000_000:
                raise ValueError("Invalid request length")
            req = json.loads(self.rfile.read(length))
            text = req["text"]
            if not isinstance(text, str) or not text.strip() or len(text) > 200000:
                raise ValueError("Invalid text")
            engine = self.server.runtime.models[req["engine"]]
            voice = self.server.runtime.voices[req["engine"]][req["voice"]]
            speed = float(req["speed"])
            if speed not in (0.8, 1.0, 1.2, 1.5) or req.get("style") != "neutral":
                raise ValueError("Unsupported speed or style")
            if isinstance(engine, (GrainSpeech, MovaSidecar, FishSpeechSidecar)) and speed != 1.0:
                raise ValueError("Engine supports its native speech speed")
            sections = list(parts(text, getattr(engine, "max_chars", 240)))
            if not sections:
                raise ValueError("Empty text")
            # Inter-part pause: default 0 for liltts engines (the reference inserts none,
            # pinned liltts speak.py:284), 120 ms for the engines this worker hosts today
            # (it has no liltts engine); TTS_PART_PAUSE_MS overrides either default, and
            # a request tuning part_pause_ms overrides both (engine-tuning-ui 2.2).
            pause_ms = request_pause_ms(req["engine"], req.get("tuning"))
        except (ValueError, KeyError, TypeError):
            self.send_error(400)
            return
        if not self.server.runtime.lock.acquire(blocking=False):
            self.send_error(409, "Worker busy")
            return
        try:
            self.connection.settimeout(20)
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("X-Audio-Sample-Rate", str(engine.rate))
            self.end_headers()
            start = time.monotonic()
            total = sum(len(part) for part in sections)
            work = 0
            samples = 0
            self.event({"type": "progress", "completed": 0, "total": len(sections),
                        "work_completed": 0, "work_total": total, "rendered_seconds": 0})
            for index, part in enumerate(sections):
                if index and pause_ms > 0:
                    silence = bytes(int(engine.rate * pause_ms / 1000.0) * 2)
                    self.event({"type": "audio", "pcm": base64.b64encode(silence).decode()})
                    samples += len(silence) // 2
                for audio in engine.stream(part, speaker=voice, speed=speed):
                    if not audio.size or not np.isfinite(audio).all():
                        raise RuntimeError("Invalid audio chunk")
                    for offset in range(0, len(audio), 16384):
                        pcm = (np.clip(audio[offset:offset+16384], -1, 1) * 32767).astype("<i2").tobytes()
                        self.event({"type": "audio", "pcm": base64.b64encode(pcm).decode()})
                        samples += len(pcm) // 2
                work += len(part)
                self.event({"type": "progress", "completed": index + 1, "total": len(sections),
                            "work_completed": work, "work_total": total, "rendered_seconds": samples / engine.rate})
            if not samples:
                raise RuntimeError("No audio produced")
            self.event({"type": "done", "samples": samples, "synthesis_seconds": time.monotonic() - start})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except Exception as error:
            try:
                self.event({"type": "error", "message": str(error)[:300]})
            except OSError:
                pass
        finally:
            self.server.runtime.lock.release()

    def event(self, event):
        self.wfile.write(json.dumps(event, separators=(",", ":")).encode() + b"\n")
        self.wfile.flush()

    def direct_book(self):
        runtime = self.server.runtime
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 16 * 1024 * 1024:
                raise ValueError("Invalid direction request size")
            data = self.rfile.read(length)
            json.loads(data)
        except (ValueError, TypeError):
            self.send_error(400)
            return
        if not runtime.lock.acquire(timeout=60):
            self.send_error(409, "Worker busy")
            return
        try:
            response = direct_book(data, runtime.cast_model)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as error:
            self.log_error("Book analysis failed: %s", str(error)[:250])
            self.send_error(500, "Book direction failed")
        finally:
            runtime.lock.release()

    def mix_book(self):
        runtime = self.server.runtime
        if not runtime.production:
            self.send_error(404, "Book soundtrack library unavailable")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_ARCHIVE:
                raise ValueError("Invalid mix archive size")
            with tempfile.TemporaryDirectory() as work:
                archive, output = Path(work) / "clips.zip", Path(work) / "mix.wav"
                with archive.open("wb") as file:
                    remaining = length
                    while remaining:
                        chunk = self.rfile.read(min(remaining, 1024 * 1024))
                        if not chunk:
                            raise ValueError("Incomplete mix archive")
                        file.write(chunk)
                        remaining -= len(chunk)
                samples = mix_book(archive, output, runtime.assets)
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(output.stat().st_size))
                self.send_header("X-Audio-Samples", str(samples))
                self.end_headers()
                with output.open("rb") as file:
                    shutil.copyfileobj(file, self.wfile)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as error:
            self.log_error("Book mixing failed: %s", str(error)[:250])
            self.send_error(500, "Audiobooker mixing failed")

    def mix_demo(self):
        demo = self.server.runtime.demo
        if demo is None:
            self.send_error(404,"Reference scene not installed")
            return
        try:
            length = int(self.headers.get("Content-Length","0"))
            if not 0 < length <= 4096:
                raise ValueError("Invalid request length")
            request = json.loads(self.rfile.read(length))
            gains = {key:float(request[key]) for key in ("music","ambience","effect")}
            offset = int(request["offset_ms"])
            if not all(0 <= gain <= 1 for gain in gains.values()) or not 0 <= offset <= 5000:
                raise ValueError("Invalid mix settings")
        except (ValueError,TypeError,KeyError):
            self.send_error(400)
            return
        try:
            import soundfile as sf
            from audiobooker.mix_sfx import mix_chapter
            cues={"ambients":[{"file":"test-fire.wav","start_seg":0,"end_seg":5,"volume":gains["ambience"]},
                              {"file":"test-music.wav","start_seg":0,"end_seg":5,"volume":gains["music"]}],
                  "oneshots":[{"file":"test-cup.wav","segment":3,"offset_ms":offset,"volume":gains["effect"]}]}
            result=mix_chapter(demo/"segments",demo/"segments.json",demo/"sfx",cues,24000)
            output=io.BytesIO()
            sf.write(output,result,24000,format="WAV")
            payload=output.getvalue()
            self.send_response(200)
            self.send_header("Content-Type","audio/wav")
            self.send_header("Content-Length",str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except (BrokenPipeError,ConnectionResetError):
            pass
        except Exception as error:
            self.log_error("Mixing example failed: %s",str(error)[:200])
            self.send_error(500,"Reference mixer failed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--models", type=Path, default=Path("models"))
    parser.add_argument("--reference", type=Path, default=Path("Audiobooker"))
    parser.add_argument("--demo", type=Path, default=Path("results/audiobooker"))
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8099)
    parser.add_argument("--coordinator", required=True, help="Permitted coordinator IP")
    args = parser.parse_args()
    token = os.environ.get("TTS_CM5_TOKEN", "")
    if len(token) < 32:
        raise SystemExit("Set TTS_CM5_TOKEN to a random secret of at least 32 characters")
    runtime = Runtime(args.models,args.reference,args.demo)
    server = ThreadingHTTPServer((args.bind, args.port), Handler)
    server.runtime = runtime
    server.token = token
    server.allowed = {args.coordinator, "127.0.0.1", "::1"}
    print("Orange Pi NPU worker ready", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        for engine in runtime.models.values():
            engine.close()


if __name__ == "__main__":
    main()
