"""Tests for the fish-speech sidecar, client and control helper
(openspec fish-speech-batch-engine 2.4): probe skip, streaming finite PCM,
token guard, single slot, text cap, and the control helper's systemctl
mapping — all against loopback servers with a fake synthesizer (no torch)."""
import base64
import json
import os
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

import numpy as np

from src.cluster import fishspeech_control as fish_control_helper
from src.cluster import fishspeech_sidecar as sidecar
from src.cluster.fishspeech_client import FISH_VOICES, FishSpeechSidecar

TOKEN = "x" * 32
PCM = np.array([0, 1000, -1000, 32767, -32767], dtype="<i2").tobytes()


def http_call(method, url, token, timeout=10, body="default"):
    """One bearer-authed request against a loopback test server; returns
    (status, parsed JSON body, or raw bytes when the body is not JSON)."""
    headers = {"Authorization": "Bearer " + token} if token is not None else {}
    if body == "default":
        body = b"{}" if method == "POST" else None
    request = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status, payload = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, payload = error.code, error.read()
        error.close()
    try:
        return status, json.loads(payload)
    except ValueError:
        return status, payload


def ndjson_call(url, token, payload):
    """POST /render and read the NDJSON event lines; returns (status, headers,
    events)."""
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode(), method="POST",
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        response = urllib.request.urlopen(request, timeout=10)
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers), []
    with response:
        events = [json.loads(line) for line in response]
        return response.status, dict(response.headers), events


class FakeSynth:
    """Stand-in for sidecar.Synthesizer: no torch, fixed NDJSON events."""

    def __init__(self, events=None, error=None):
        self.lock = threading.Lock()
        self.events = events if events is not None else [
            {"type": "audio", "pcm": base64.b64encode(PCM).decode()},
            {"type": "audio", "pcm": base64.b64encode(PCM).decode()},
            {"type": "done", "samples": 2 * (len(PCM) // 2), "synthesis_seconds": 1.5},
        ]
        self.error = error
        self.calls = []

    def health(self):
        return {"ok": True, "engine": "fish-speech-uk", "voices": list(FISH_VOICES),
                "threads": 4, "sample_rate": sidecar.SAMPLE_RATE, "precision": "fp32",
                "busy": self.lock.locked()}

    def render(self, text, voice):
        self.calls.append((text, voice))
        if self.error is not None:
            raise self.error
        for event in self.events:
            yield event


class LoopbackServerTest(unittest.TestCase):
    def serve(self, server):
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.stop_server, server, thread)
        self.url = f"http://127.0.0.1:{server.server_address[1]}"
        return server

    @staticmethod
    def stop_server(server, thread):
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    def serve_sidecar(self, synth):
        server = ThreadingHTTPServer(("127.0.0.1", 0), sidecar.Handler)
        server.synth, server.token = synth, TOKEN
        return self.serve(server)


class SidecarHandlerTest(LoopbackServerTest):
    """The sidecar HTTP surface: token guard, health, streaming /render."""

    def setUp(self):
        self.synth = FakeSynth()
        self.serve_sidecar(self.synth)

    def test_health_requires_the_token(self):
        self.assertEqual(http_call("GET", self.url + "/health", "wrong")[0], 403)
        self.assertEqual(http_call("GET", self.url + "/health", None)[0], 403)
        status, health = http_call("GET", self.url + "/health", TOKEN)
        self.assertEqual(status, 200)
        self.assertEqual(health["engine"], "fish-speech-uk")
        self.assertEqual(health["sample_rate"], 44100)
        self.assertEqual(health["voices"], ["tetiana"])

    def test_unknown_get_path_is_404(self):
        self.assertEqual(http_call("GET", self.url + "/nope", TOKEN)[0], 404)

    def test_render_streams_ndjson_at_44100(self):
        status, headers, events = ndjson_call(
            self.url + "/render", TOKEN, {"text": "Доброго дня!", "voice": "tetiana"})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("X-Audio-Sample-Rate"), "44100")
        self.assertEqual([event["type"] for event in events], ["audio", "audio", "done"])
        self.assertEqual(base64.b64decode(events[0]["pcm"]), PCM)
        self.assertEqual(events[-1]["samples"], 2 * (len(PCM) // 2))
        self.assertEqual(self.synth.calls, [("Доброго дня!", "tetiana")])

    def test_render_token_guard(self):
        status, _, events = ndjson_call(
            self.url + "/render", "wrong", {"text": "Доброго дня!", "voice": "tetiana"})
        self.assertEqual(status, 403)
        self.assertEqual(events, [])
        self.assertEqual(self.synth.calls, [])  # the synthesizer is never touched

    def test_render_rejects_bad_requests(self):
        for payload in ({"text": "", "voice": "tetiana"},
                        {"text": "x" * (sidecar.MAX_TEXT_CHARS + 1), "voice": "tetiana"},
                        {"text": "Доброго дня!", "voice": "unknown"},
                        {"text": "Доброго дня!"},
                        {"voice": "tetiana"}):
            status, _, _ = ndjson_call(self.url + "/render", TOKEN, payload)
            self.assertEqual(status, 400, payload)
        self.assertEqual(self.synth.calls, [])

    def test_single_slot_busy_is_409(self):
        self.assertTrue(self.synth.lock.acquire(blocking=False))
        try:
            status, _, _ = ndjson_call(
                self.url + "/render", TOKEN, {"text": "Доброго дня!", "voice": "tetiana"})
            self.assertEqual(status, 409)
        finally:
            self.synth.lock.release()

    def test_render_failure_becomes_an_error_event(self):
        synth = FakeSynth(error=RuntimeError("decode exploded"))
        self.serve_sidecar(synth)
        status, _, events = ndjson_call(
            self.url + "/render", TOKEN, {"text": "Доброго дня!", "voice": "tetiana"})
        self.assertEqual(status, 200)  # headers already streamed
        self.assertEqual(events, [{"type": "error", "message": "decode exploded"}])


class ClientTest(LoopbackServerTest):
    """The worker-side client: probe skip, streaming finite PCM, error events."""

    def setUp(self):
        self.serve_sidecar(FakeSynth())

    def test_probe_skips_unreachable_and_empty_configs(self):
        self.assertFalse(FishSpeechSidecar.available("http://127.0.0.1:9", TOKEN))
        self.assertFalse(FishSpeechSidecar.available("", ""))  # empty compose passthrough
        self.assertFalse(FishSpeechSidecar.available("http://127.0.0.1:9", ""))
        self.assertFalse(FishSpeechSidecar.available("not-a-url", TOKEN))

    def test_probe_accepts_the_live_sidecar_and_rejects_a_wrong_token(self):
        self.assertTrue(FishSpeechSidecar.available(self.url, TOKEN))
        self.assertFalse(FishSpeechSidecar.available(self.url, "wrong"))

    def test_stream_yields_finite_float32_pcm(self):
        client = FishSpeechSidecar(self.url, TOKEN)
        self.assertEqual(client.rate, 44100)
        chunks = list(client.stream("Доброго дня!", speaker="tetiana", speed=1.0))
        self.assertEqual(len(chunks), 2)
        audio = np.concatenate(chunks)
        self.assertEqual(audio.dtype, np.float32)
        self.assertTrue(np.isfinite(audio).all())
        self.assertTrue((np.abs(audio) <= 1.0).all())
        expected = np.frombuffer(PCM, dtype="<i2").astype(np.float32) / 32767.0
        np.testing.assert_allclose(audio, np.concatenate([expected, expected]))

    def test_stream_rejects_non_native_speed(self):
        client = FishSpeechSidecar(self.url, TOKEN)
        with self.assertRaises(ValueError):
            list(client.stream("Доброго дня!", speaker="tetiana", speed=1.2))

    def test_stream_error_event_raises(self):
        synth = FakeSynth(events=[{"type": "error", "message": "sidecar boom"}])
        self.serve_sidecar(synth)
        client = FishSpeechSidecar(self.url, TOKEN)
        with self.assertRaises(RuntimeError) as raised:
            list(client.stream("Доброго дня!", speaker="tetiana"))
        self.assertIn("sidecar boom", str(raised.exception))

    def test_voices_and_constants(self):
        self.assertEqual(FISH_VOICES, ("tetiana",))
        self.assertEqual(FishSpeechSidecar.max_chars, 1000)
        self.assertEqual(sidecar.SAMPLE_RATE, 44100)
        self.assertEqual(sidecar.DECODE_CHUNK, 256)


def fake_systemctl(state, log=None, fail=()):
    """systemctl fake driven by a state dict ("active" bool); records every
    call; actions listed in fail exit 1 with a message instead of succeeding."""
    def run(arguments):
        action, unit = arguments
        if log is not None:
            log.append([action, unit])
        if action in ("start", "stop", "restart"):
            if action in fail:
                return 1, f"systemctl {action} failed"
            state["active"] = action != "stop"
            return 0, ""
        return (0, "active") if state["active"] else (3, "inactive")
    return run


class FishControlHelperTest(LoopbackServerTest):
    """fishspeech_control.py: status/load/unload against a fake systemctl,
    token enforcement, and the fish-speech-sidecar unit mapping."""

    def setUp(self):
        self.state, self.calls = {"active": False}, []
        self.server = self.serve(ThreadingHTTPServer(("127.0.0.1", 0), fish_control_helper.Handler))
        self.server.token, self.server.unit = TOKEN, "fish-speech-sidecar"
        self.server.runner = fake_systemctl(self.state, self.calls)

    def test_status_reports_unit_state(self):
        self.state["active"] = True
        self.assertEqual(http_call("GET", self.url + "/status", TOKEN),
                         (200, {"active": True, "unit": "fish-speech-sidecar"}))

    def test_load_starts_the_unit(self):
        status, payload = http_call("POST", self.url + "/load", TOKEN)
        self.assertEqual((status, payload), (202, {"ok": True, "active": True}))
        self.assertEqual(self.calls, [["start", "fish-speech-sidecar"],
                                      ["is-active", "fish-speech-sidecar"]])

    def test_unload_stops_the_unit(self):
        self.state["active"] = True
        status, payload = http_call("POST", self.url + "/unload", TOKEN)
        self.assertEqual((status, payload), (200, {"ok": True, "active": False}))
        self.assertEqual(self.calls[0], ["stop", "fish-speech-sidecar"])

    def test_wrong_or_missing_token_is_403(self):
        self.assertEqual(http_call("GET", self.url + "/status", "wrong")[0], 403)
        self.assertEqual(http_call("POST", self.url + "/load", None)[0], 403)
        self.assertEqual(self.calls, [])  # systemctl is never touched without the token

    def test_systemctl_failure_is_500(self):
        self.server.runner = fake_systemctl(self.state, self.calls, fail=("start",))
        status, payload = http_call("POST", self.url + "/load", TOKEN)
        self.assertEqual((status, payload), (500, {"error": "systemctl start failed"}))

    def test_short_token_refuses_to_start(self):
        with mock.patch.dict(os.environ, {"FISH_CONTROL_TOKEN": "too-short"}, clear=True), \
             mock.patch("sys.argv", ["fishspeech_control"]):
            with self.assertRaises(SystemExit):
                fish_control_helper.main()


if __name__ == "__main__":
    unittest.main()
