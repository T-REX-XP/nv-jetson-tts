"""Runtime engine tuning tests (openspec engine-tuning-ui 2.1-2.3).

Covers the tuning plumbing on the worker side: normalize_tuning (tolerant
key/value normalization), UkrainianFrontEnd.from_tuning (tuning applied over
the env-derived stages, unset keys preserved), FrontendCache (config-keyed
build cache), the CM5 worker's request_pause_ms (key application + unknown-key
tolerance) and the cluster agent's render passthrough (the tuning object
reaches the cm5 handler unfiltered). Pure logic with fake stages — no ONNX
models, no model files: CI-safe.
"""
import contextlib
import io
import json
import os
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

import numpy as np

from src.engines import ukrainian_stress
from src.engines.ukrainian_stress import (ACUTE, FrontendCache, UkrainianFrontEnd,
                                          normalize_tuning)


class NormalizeTuningTest(unittest.TestCase):
    def test_recognized_keys_with_valid_values_survive(self):
        self.assertEqual(
            normalize_tuning({"neural_stress": False, "dictionary_stress": True,
                              "verbalizer": False, "part_pause_ms": 250}),
            {"neural_stress": False, "dictionary_stress": True,
             "verbalizer": False, "part_pause_ms": 250.0})

    def test_unset_keys_stay_absent(self):
        self.assertEqual(normalize_tuning({}), {})
        self.assertEqual(normalize_tuning(None), {})
        self.assertEqual(normalize_tuning("junk"), {})
        self.assertEqual(normalize_tuning({"neural_stress": True}), {"neural_stress": True})

    def test_unknown_keys_are_dropped(self):
        self.assertEqual(normalize_tuning({"bogus": 1, "neural_stress": True}),
                         {"neural_stress": True})

    def test_invalid_values_are_dropped(self):
        # Wrong types never reach the stages.
        self.assertEqual(normalize_tuning({"neural_stress": 1}), {})
        self.assertEqual(normalize_tuning({"neural_stress": "off"}), {})
        self.assertEqual(normalize_tuning({"verbalizer": None}), {})
        # A JSON boolean is not a pause number; negatives and non-finite are out.
        self.assertEqual(normalize_tuning({"part_pause_ms": True}), {})
        self.assertEqual(normalize_tuning({"part_pause_ms": -5}), {})
        self.assertEqual(normalize_tuning({"part_pause_ms": "250"}), {})
        self.assertEqual(normalize_tuning({"part_pause_ms": float("nan")}), {})
        self.assertEqual(normalize_tuning({"part_pause_ms": float("inf")}), {})
        # Ints are fine and normalize to float.
        self.assertEqual(normalize_tuning({"part_pause_ms": 0}), {"part_pause_ms": 0.0})


class FakeNeural:
    def __init__(self, threads=1):
        self.threads = threads

    def annotate(self, text, mark=ACUTE):
        return text


class FakeVerbalizer:
    def __init__(self, threads=1):
        self.threads = threads

    def __call__(self, text):
        return text


def dictionary(word):
    return word


class FromTuningTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_unset_keys_keep_the_env_derived_stages(self):
        with mock.patch.object(ukrainian_stress, "NeuralStress", FakeNeural), \
             mock.patch.object(ukrainian_stress, "Verbalizer", FakeVerbalizer):
            # Cleared env: neural is off (TTS_STRESS_NEURAL unset), the verbalizer
            # is auto (load attempted) — exactly from_env behavior, no tuning.
            frontend = UkrainianFrontEnd.from_tuning(dictionary=dictionary, tuning={})
            self.assertIsNone(frontend.neural)
            self.assertIsInstance(frontend.verbalizer, FakeVerbalizer)
            self.assertIs(frontend.dictionary, dictionary)
            # Env off for the verbalizer too: neither stage loads.
            with mock.patch.dict(os.environ, {"TTS_VERBALIZER": "off"}):
                frontend = UkrainianFrontEnd.from_tuning(dictionary=dictionary, tuning=None)
                self.assertIsNone(frontend.neural)
                self.assertIsNone(frontend.verbalizer)
            # Env on: both stages load, still with no tuning stored.
            with mock.patch.dict(os.environ, {"TTS_STRESS_NEURAL": "1", "TTS_VERBALIZER": "auto"}):
                frontend = UkrainianFrontEnd.from_tuning(dictionary=dictionary, tuning=None)
                self.assertIsInstance(frontend.neural, FakeNeural)
                self.assertIsInstance(frontend.verbalizer, FakeVerbalizer)

    def test_set_keys_force_their_stage(self):
        with mock.patch.object(ukrainian_stress, "NeuralStress", FakeNeural), \
             mock.patch.object(ukrainian_stress, "Verbalizer", FakeVerbalizer):
            # Forced off wins over an env that would enable the stage.
            with mock.patch.dict(os.environ, {"TTS_STRESS_NEURAL": "1", "TTS_VERBALIZER": "auto"}):
                frontend = UkrainianFrontEnd.from_tuning(
                    dictionary=dictionary,
                    tuning={"neural_stress": False, "verbalizer": False})
                self.assertIsNone(frontend.neural)
                self.assertIsNone(frontend.verbalizer)
            # Forced on wins over an env that would disable it.
            frontend = UkrainianFrontEnd.from_tuning(
                dictionary=dictionary,
                tuning={"neural_stress": True, "verbalizer": True})
            self.assertIsInstance(frontend.neural, FakeNeural)
            self.assertIsInstance(frontend.verbalizer, FakeVerbalizer)

    def test_dictionary_stress_false_drops_the_dictionary(self):
        frontend = UkrainianFrontEnd.from_tuning(
            dictionary=dictionary, tuning={"dictionary_stress": False})
        self.assertIsNone(frontend.dictionary)
        frontend = UkrainianFrontEnd.from_tuning(
            dictionary=dictionary, tuning={"dictionary_stress": True})
        self.assertIs(frontend.dictionary, dictionary)
        # Unset keeps the caller's dictionary (today's always-on fallback).
        frontend = UkrainianFrontEnd.from_tuning(dictionary=dictionary, tuning={})
        self.assertIs(frontend.dictionary, dictionary)

    def test_forced_on_stage_fails_open_to_stderr(self):
        # A missing model never breaks synthesis; the diagnostic stays off stdout.
        def broken(threads=1):
            raise FileNotFoundError("model.onnx missing")

        stderr = io.StringIO()
        with mock.patch.object(ukrainian_stress, "NeuralStress", broken), \
             contextlib.redirect_stderr(stderr):
            frontend = UkrainianFrontEnd.from_tuning(
                dictionary=dictionary, tuning={"neural_stress": True})
        self.assertIsNone(frontend.neural)
        self.assertIn("Neural stress unavailable", stderr.getvalue())

    def test_unknown_keys_and_bad_values_are_ignored(self):
        with mock.patch.object(ukrainian_stress, "NeuralStress", FakeNeural):
            with mock.patch.dict(os.environ, {"TTS_STRESS_NEURAL": "1"}):
                frontend = UkrainianFrontEnd.from_tuning(
                    dictionary=dictionary,
                    tuning={"bogus": True, "neural_stress": "yes", "part_pause_ms": -1})
                # Invalid neural_stress drops out -> env-derived stage returns.
                self.assertIsInstance(frontend.neural, FakeNeural)


class FrontendCacheTest(unittest.TestCase):
    def test_same_config_builds_once(self):
        builds = []

        def builder(tuning):
            builds.append(tuning)
            return ("frontend", len(builds))

        cache = FrontendCache(builder)
        first = cache.get({"neural_stress": False})
        self.assertIs(cache.get({"neural_stress": False}), first)
        self.assertIs(cache.get({"neural_stress": False, "bogus": 1}), first)
        self.assertEqual(len(builds), 1)

    def test_distinct_configs_build_distinct_frontends(self):
        cache = FrontendCache(lambda tuning: object())
        default = cache.get({})
        tuned = cache.get({"neural_stress": False})
        self.assertIsNot(default, tuned)
        self.assertIs(cache.get({}), default)
        self.assertIs(cache.get({"neural_stress": False}), tuned)
        # Key order does not matter: the config is normalized.
        self.assertIs(cache.get({"part_pause_ms": 100, "neural_stress": False}),
                      cache.get({"neural_stress": False, "part_pause_ms": 100}))

    def test_cache_is_bounded(self):
        cache = FrontendCache(lambda tuning: object(), limit=2)
        first = cache.get({"neural_stress": False})
        cache.get({"neural_stress": True})
        cache.get({"verbalizer": True})  # evicts the least-recently-used entry
        self.assertEqual(len(cache._entries), 2)
        # The evicted config rebuilds on next use.
        self.assertIsNot(cache.get({"neural_stress": False}), first)

    def test_key_normalizes_before_caching(self):
        self.assertEqual(FrontendCache.key({"b": 1, "a": True}),
                         FrontendCache.key({"a": True, "b": 1}))
        self.assertEqual(FrontendCache.key({"bogus": 1}), FrontendCache.key({}))
        self.assertEqual(FrontendCache.key(None), "{}")


class Cm5RequestPauseTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {}, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        from src.cluster.cm5_worker import request_pause_ms
        self.request_pause_ms = request_pause_ms

    def test_tuning_pause_overrides_the_env_default(self):
        self.assertEqual(self.request_pause_ms("piper-rknn-lada", {"part_pause_ms": 250}), 250.0)
        with mock.patch.dict(os.environ, {"TTS_PART_PAUSE_MS": "500"}):
            self.assertEqual(self.request_pause_ms("piper-rknn-lada", {"part_pause_ms": 250}), 250.0)

    def test_unset_pause_keeps_the_env_derived_default(self):
        self.assertEqual(self.request_pause_ms("piper-rknn-lada", None), 120.0)
        self.assertEqual(self.request_pause_ms("piper-rknn-lada", {}), 120.0)
        self.assertEqual(self.request_pause_ms("liltts-gpu", {}), 0.0)
        with mock.patch.dict(os.environ, {"TTS_PART_PAUSE_MS": "500"}):
            self.assertEqual(self.request_pause_ms("piper-rknn-lada", {}), 500.0)

    def test_unknown_keys_and_invalid_values_are_ignored(self):
        # The stress-chain keys are meaningless for the CM5 engines; they (and
        # any unknown key) must never fail the request.
        self.assertEqual(
            self.request_pause_ms("piper-rknn-lada",
                                  {"neural_stress": False, "bogus": 1, "part_pause_ms": -5}),
            120.0)
        self.assertEqual(self.request_pause_ms("piper-rknn-lada", "junk"), 120.0)


class _FakeEngine:
    rate = 24000
    max_chars = 240

    def stream(self, part, speaker=None, speed=1.0):
        yield np.zeros(240, dtype=np.float32)

    def close(self):
        pass


class _FakeRuntime:
    def __init__(self):
        self.lock = threading.Lock()
        self.models = {"piper-rknn-lada": _FakeEngine()}
        self.voices = {"piper-rknn-lada": {"lada": 0}}


class RenderPassthroughTest(unittest.TestCase):
    """The cluster agent delegates /render to the cm5 worker handler, which reads
    the request body itself — the tuning object must ride through unfiltered."""

    def test_render_tuning_reaches_the_cm5_handler(self):
        from src.cluster import cm5_worker
        from src.cluster.cluster_agent import AgentHandler

        handler_class = type("WorkerHandler", (AgentHandler, cm5_worker.Handler), {})
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler_class)
        server.runtime = _FakeRuntime()
        server.token = "test-token-0123456789abcdef"
        server.allowed = {"127.0.0.1", "::1"}
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        try:
            captured = {}
            original = cm5_worker.request_pause_ms

            def spy(engine, tuning):
                captured["engine"] = engine
                captured["tuning"] = tuning
                return original(engine, tuning)

            body = json.dumps({
                "text": "Привіт.", "engine": "piper-rknn-lada", "voice": "lada",
                "style": "neutral", "speed": 1.0,
                "tuning": {"part_pause_ms": 250, "neural_stress": False},
            }).encode()
            request = urllib.request.Request(
                f"http://127.0.0.1:{server.server_port}/render", data=body,
                headers={"Authorization": "Bearer " + server.token,
                         "Content-Type": "application/json"}, method="POST")
            with mock.patch.object(cm5_worker, "request_pause_ms", spy):
                with urllib.request.urlopen(request, timeout=10) as response:
                    self.assertEqual(response.status, 200)
                    events = [json.loads(line) for line in response.read().splitlines()]
            # The cm5 handler saw the tuning object exactly as sent.
            self.assertEqual(captured["engine"], "piper-rknn-lada")
            self.assertEqual(captured["tuning"],
                             {"part_pause_ms": 250, "neural_stress": False})
            self.assertEqual(events[-1]["type"], "done")
            self.assertGreater(events[-1]["samples"], 0)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
