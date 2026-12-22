"""Use the distributed TTS coordinator as Audiobooker's two synthesis backends.

The reference project's Kokoro and ElevenLabs interfaces are reused as
adapter slots. Requests go exclusively to the authenticated local service.
"""

import base64
import json
import time
import urllib.request
from threading import Lock

import numpy as np


class Coordinator:
    def __init__(self, base: str, password: str):
        self.base = base.rstrip("/")
        self.headers = {"Authorization": "Basic " + base64.b64encode(("admin:" + password).encode()).decode(),
                        "X-TTS-Admin": "1", "Content-Type": "application/json"}
        self.timings = []
        self.lock = Lock()

    def request(self, path, body=None):
        request = urllib.request.Request(self.base+path, headers=self.headers,
                                         data=json.dumps(body).encode() if body is not None else None)
        return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=300)

    def state(self):
        with self.request("/api/state") as response:
            return json.load(response)

    def stream(self, text: str, profile: str, speed: float = 1.0):
        engine, voice, style = profile.split("|")
        # The coordinator supports these explicit playback speeds.
        speed = min((0.8, 1.0, 1.2, 1.5), key=lambda allowed: abs(allowed-speed))
        start = time.monotonic()
        with self.request("/api/speech/stream", {"text": text, "prefs": {
                "engine": engine, "voice": voice, "style": style, "speed": speed, "format": "wav"}}) as response:
            job_id = response.headers["X-Tts-Job-Id"]
            rate = int(response.headers["X-Audio-Sample-Rate"])
            first = response.read(512)
            first_seconds = time.monotonic()-start
            data = first + response.read()
        if not data or len(data) % 2:
            raise RuntimeError("The hardware worker returned incomplete PCM")
        job = next((job for job in self.state()["jobs"] if job["id"] == job_id), None)
        if not job or job["state"] != "completed":
            raise RuntimeError(f"Synthesis job {job_id} did not complete successfully")
        samples = np.frombuffer(data, dtype="<i2").astype(np.float32)/32768
        with self.lock:
            self.timings.append({"job_id": job_id, "engine": engine, "voice": voice, "style": style,
                                 "audio_seconds": len(samples)/rate, "first_pcm_seconds": first_seconds,
                                 "elapsed_seconds": time.monotonic()-start})
        return samples, rate


class NarratorAdapter:
    def __init__(self, coordinator):
        self.coordinator = coordinator

    def synth(self, text, voice, speed=1.0):
        return self.coordinator.stream(text, voice, speed)


class DialogueAdapter:
    def __init__(self, coordinator):
        self.coordinator = coordinator

    def synth(self, text, voice_id, settings):
        # Style is part of the cast profile. The reference's cloud-specific
        # numeric controls have no identical meaning for the local models.
        return self.coordinator.stream(text, voice_id)
