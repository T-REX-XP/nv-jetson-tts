import argparse
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from src.cluster import mova_control as control_helper
from src.cluster.cluster_agent import (AgentHandler, control_helpers, detect_platform, detect_roles,
                                       env_int, fish_control, forward_control, mova_control,
                                       node_version, registration, resolve_roles)


def make_args(port=8099, advertise=None):
    return argparse.Namespace(name="node", roles=["tts"], port=port,
                              advertise_port=advertise, exporter_port=None)


class EnvIntTest(unittest.TestCase):
    def test_unset_and_empty_fall_back_to_default(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(env_int("TTS_NODE_ADVERTISE_PORT", 0), 0)
        with mock.patch.dict(os.environ, {"TTS_NODE_ADVERTISE_PORT": ""}):
            self.assertEqual(env_int("TTS_NODE_ADVERTISE_PORT", 0), 0)

    def test_valid_and_invalid_values(self):
        with mock.patch.dict(os.environ, {"TTS_NODE_ADVERTISE_PORT": "35099"}):
            self.assertEqual(env_int("TTS_NODE_ADVERTISE_PORT", 0), 35099)
        with mock.patch.dict(os.environ, {"TTS_NODE_ADVERTISE_PORT": "abc"}):
            self.assertEqual(env_int("TTS_NODE_ADVERTISE_PORT", 7), 7)


class RegistrationTest(unittest.TestCase):
    def test_advertised_port_defaults_to_bind_port(self):
        request = registration(make_args(), {"id": "x", "token": "t"})
        self.assertEqual(request["port"], 8099)

    def test_advertise_port_overrides_bind_port(self):
        request = registration(make_args(advertise=35099), {"id": "x", "token": "t"})
        self.assertEqual(request["port"], 35099)

    def test_request_carries_identity_and_roles(self):
        request = registration(make_args(), {"id": "abc", "token": "sekret"})
        self.assertEqual(request["id"], "abc")
        self.assertEqual(request["token"], "sekret")
        self.assertEqual(request["roles"], ["tts"])


class DetectRolesTest(unittest.TestCase):
    def test_detection_covers_probed_capabilities(self):
        with tempfile.TemporaryDirectory() as models, \
             tempfile.TemporaryDirectory() as storage:
            Path(models, "supertonic3").mkdir()
            args = argparse.Namespace(models=Path(models), storage=Path(storage))
            self.assertEqual(detect_roles(args, ["libmp3lame"]),
                             ["tts", "transcode", "storage"])

    def test_empty_probes_claim_only_readable_storage(self):
        with tempfile.TemporaryDirectory() as models, \
             tempfile.TemporaryDirectory() as storage:
            args = argparse.Namespace(models=Path(models), storage=Path(storage))
            self.assertEqual(detect_roles(args, []), ["storage"])
            self.assertEqual(detect_roles(args, ["libmp3lame"]), ["transcode", "storage"])

    def test_missing_models_dir_claims_no_tts(self):
        args = argparse.Namespace(models=Path("definitely-missing"), storage=Path("also-missing"))
        self.assertEqual(detect_roles(args, []), [])

    def test_provisioning_intent_claims_tts(self):
        args = argparse.Namespace(models=Path("definitely-missing"), storage=Path("also-missing"))
        self.assertEqual(detect_roles(args, [], prepare_tts=True), ["tts"])


class ResolveRolesTest(unittest.TestCase):
    def setUp(self):
        self.args = argparse.Namespace(models=Path("models"), storage=Path("shared"))

    def test_auto_resolves_to_detection(self):
        with mock.patch("src.cluster.cluster_agent.detect_roles", return_value=["tts"]) as detected:
            self.assertEqual(resolve_roles("auto", self.args, [], True), ["tts"])
        detected.assert_called_once_with(self.args, [], True)

    def test_explicit_roles_replace_detection(self):
        self.assertEqual(resolve_roles("tts,storage", self.args, ["ffmpeg"]), ["tts", "storage"])

    def test_invalid_explicit_roles_are_rejected(self):
        with self.assertRaises(ValueError):
            resolve_roles("tts,bogus", self.args, [])
        with self.assertRaises(ValueError):
            resolve_roles("tts,tts", self.args, [])


def probe_overrides(reads=None, devices=(), smi=None, npu=False):
    """Injectable filesystem for detect_platform: a reads dict of path ->
    content (missing paths raise OSError), full paths of existing /dev
    device nodes, an optional nvidia-smi path and the rknpu device flag."""
    def read_text(path):
        if path in (reads or {}):
            return reads[path]
        raise OSError(f"missing {path}")

    def glob(pattern):
        prefix = pattern[:-1] if pattern.endswith("*") else pattern
        return [device for device in devices if device.startswith(prefix)]

    def exists(path):
        return path == "/dev/rknpu" and npu

    return {"read_text": read_text, "glob": glob,
            "exists": exists, "which": lambda name: smi if name == "nvidia-smi" else None}


class DetectPlatformTest(unittest.TestCase):
    def test_soc_is_last_compatible_entry(self):
        probes = probe_overrides(reads={"/proc/device-tree/compatible":
                                        "rockchip,rk3588s-orangepi-5\0rockchip,rk3588s\0rockchip,rk3588\0"})
        result = detect_platform(machine="aarch64", **probes)
        self.assertEqual(result, {"arch": "aarch64", "soc": "rockchip,rk3588", "accelerator": "cpu"})

    def test_soc_falls_back_to_soc0_machine_then_family(self):
        probes = probe_overrides(reads={"/sys/devices/soc0/machine": "Orange Pi CM5\n",
                                        "/sys/devices/soc0/family": "RK3588S"})
        result = detect_platform(machine="aarch64", **probes)
        self.assertEqual(result["soc"], "Orange Pi CM5")
        probes = probe_overrides(reads={"/sys/devices/soc0/family": "RK3588S"})
        result = detect_platform(machine="aarch64", **probes)
        self.assertEqual(result["soc"], "RK3588S")

    def test_unreadable_soc_sources_degrade_to_empty_cpu(self):
        def boom(path):
            raise OSError(f"unreadable {path}")
        result = detect_platform(machine="x86_64", read_text=boom,
                                 exists=lambda path: False,
                                 glob=lambda pattern: [], which=lambda name: None)
        self.assertEqual(result, {"arch": "x86_64", "soc": "", "accelerator": "cpu"})

    def test_rknpu_device_reports_npu_over_gpu(self):
        probes = probe_overrides(npu=True, devices=("/dev/nvidia0",))
        result = detect_platform(machine="aarch64", **probes)
        self.assertEqual(result["accelerator"], "npu")

    def test_nvidia_devices_or_smi_report_gpu(self):
        probes = probe_overrides(devices=("/dev/nvidia0", "/dev/nvidiactl"))
        self.assertEqual(detect_platform(machine="x86_64", **probes)["accelerator"], "gpu")
        probes = probe_overrides(devices=("/dev/nvhost-gpu",))
        self.assertEqual(detect_platform(machine="aarch64", **probes)["accelerator"], "gpu")
        probes = probe_overrides(smi="/usr/bin/nvidia-smi")
        self.assertEqual(detect_platform(machine="x86_64", **probes)["accelerator"], "gpu")

    def test_no_accelerator_reports_cpu(self):
        probes = probe_overrides()
        self.assertEqual(detect_platform(machine="x86_64", **probes)["accelerator"], "cpu")


class NodeVersionTest(unittest.TestCase):
    def test_env_wins_over_version_file(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work, "VERSION")
            path.write_text("v0.2.0\n")
            self.assertEqual(node_version(environ={"TTS_NODE_VERSION": "abc1234"},
                                          version_file=path), "abc1234")

    def test_build_version_precedes_the_version_file(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work, "VERSION")
            path.write_text("v0.2.0\n")
            self.assertEqual(node_version(environ={"TTS_BUILD_VERSION": "2026.01.01.42"},
                                          version_file=path), "2026.01.01.42")

    def test_build_version_alone_is_used_verbatim(self):
        self.assertEqual(node_version(environ={"TTS_BUILD_VERSION": "2026.01.01.42"},
                                      version_file=Path("missing-VERSION")),
                         "2026.01.01.42")

    def test_version_file_fallback(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work, "VERSION")
            path.write_text("v0.2.0\n")
            self.assertEqual(node_version(environ={}, version_file=path), "v0.2.0")

    def test_missing_everywhere_is_empty(self):
        # Empty compose passthroughs (${VAR:-}) fall through like unset vars.
        self.assertEqual(node_version(environ={"TTS_NODE_VERSION": "",
                                               "TTS_BUILD_VERSION": ""},
                                      version_file=Path("missing-VERSION")), "")


# ---- Model load/unload (openspec model-load-unload 1.1-1.3) ----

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


def http_call(method, url, token, timeout=10, body="default"):
    """One bearer-authed request against a loopback test server; returns
    (status, parsed JSON body, or raw bytes when the body is not JSON).
    body=None sends no request body (POST routes treat a body as optional)."""
    headers = {"Authorization": "Bearer " + token} if token is not None else {}
    if body == "default":
        body = b"{}" if method == "POST" else None
    request = urllib.request.Request(url, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status, body = response.status, response.read()
    except urllib.error.HTTPError as error:
        status, body = error.code, error.read()
        error.close()
    try:
        return status, json.loads(body)
    except ValueError:
        return status, body


class LoopbackServerTest(unittest.TestCase):
    """Base for tests driving a real ThreadingHTTPServer on a loopback
    ephemeral port; shut down cleanly after each test."""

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


class ModelControlTest(LoopbackServerTest):
    """mova_control.py helper: status/load/unload/restart against a fake
    systemctl runner, token enforcement and failure mapping."""

    def setUp(self):
        self.state, self.calls = {"active": False}, []
        self.server = self.serve(ThreadingHTTPServer(("127.0.0.1", 0), control_helper.Handler))
        self.server.token, self.server.unit = "x" * 32, "mova-sidecar"
        self.server.runner = fake_systemctl(self.state, self.calls)

    def test_status_reports_unit_state(self):
        self.state["active"] = True
        self.assertEqual(http_call("GET", self.url + "/status", "x" * 32),
                         (200, {"active": True, "unit": "mova-sidecar"}))
        self.state["active"] = False
        status, payload = http_call("GET", self.url + "/status", "x" * 32)
        self.assertEqual((status, payload["active"]), (200, False))

    def test_load_starts_the_unit(self):
        status, payload = http_call("POST", self.url + "/load", "x" * 32)
        self.assertEqual((status, payload), (202, {"ok": True, "active": True}))
        self.assertEqual(self.calls, [["start", "mova-sidecar"], ["is-active", "mova-sidecar"]])

    def test_unload_stops_the_unit(self):
        self.state["active"] = True
        status, payload = http_call("POST", self.url + "/unload", "x" * 32)
        self.assertEqual((status, payload), (200, {"ok": True, "active": False}))
        self.assertEqual(self.calls, [["stop", "mova-sidecar"], ["is-active", "mova-sidecar"]])

    def test_restart_restarts_the_unit(self):
        status, payload = http_call("POST", self.url + "/restart", "x" * 32)
        self.assertEqual((status, payload["ok"]), (200, True))
        self.assertEqual(self.calls[0], ["restart", "mova-sidecar"])

    def test_wrong_or_missing_token_is_403(self):
        self.assertEqual(http_call("GET", self.url + "/status", "wrong")[0], 403)
        self.assertEqual(http_call("POST", self.url + "/load", None)[0], 403)
        self.assertEqual(self.calls, [])  # systemctl is never touched without the token

    def test_unknown_paths_404(self):
        self.assertEqual(http_call("GET", self.url + "/nope", "x" * 32)[0], 404)
        self.assertEqual(http_call("POST", self.url + "/bogus", "x" * 32)[0], 404)

    def test_systemctl_failure_is_500(self):
        self.server.runner = fake_systemctl(self.state, self.calls, fail=("start",))
        status, payload = http_call("POST", self.url + "/load", "x" * 32)
        self.assertEqual((status, payload), (500, {"error": "systemctl start failed"}))

    def test_is_active_exit_code_decides_state(self):
        self.assertTrue(control_helper.unit_active("u", runner=fake_systemctl({"active": True})))
        self.assertFalse(control_helper.unit_active("u", runner=fake_systemctl({"active": False})))

    def test_runner_crash_degrades_instead_of_raising(self):
        def boom(arguments):
            raise FileNotFoundError("no systemctl")
        self.assertFalse(control_helper.unit_active("mova-sidecar", runner=boom))
        self.assertEqual(control_helper.control_unit("mova-sidecar", "start", runner=boom),
                         "systemctl start failed: no systemctl")

    def test_short_token_refuses_to_start(self):
        with mock.patch.dict(os.environ, {"MOVA_CONTROL_TOKEN": "too-short"}, clear=True), \
             mock.patch("sys.argv", ["mova_control"]):
            with self.assertRaises(SystemExit):
                control_helper.main()


class MovaControlConfigTest(unittest.TestCase):
    """mova_control(): both env vars are needed; empty compose passthroughs
    (${VAR:-}) count as unset and keep the feature off."""

    def test_both_envs_configured(self):
        environ = {"TTS_MOVA_CONTROL_URL": "http://127.0.0.1:8301/",
                   "TTS_MOVA_CONTROL_TOKEN": "h" * 32}
        self.assertEqual(mova_control(environ), ("http://127.0.0.1:8301", "h" * 32))

    def test_partial_or_blank_config_is_none(self):
        token = "h" * 32
        self.assertIsNone(mova_control({}))
        self.assertIsNone(mova_control({"TTS_MOVA_CONTROL_URL": "http://127.0.0.1:8301",
                                        "TTS_MOVA_CONTROL_TOKEN": ""}))
        self.assertIsNone(mova_control({"TTS_MOVA_CONTROL_URL": " ", "TTS_MOVA_CONTROL_TOKEN": token}))


class FishControlConfigTest(unittest.TestCase):
    """fish_control() mirrors mova_control() with the FISH env names, and
    control_helpers() maps each configured engine to its own helper."""

    def test_both_envs_configured(self):
        environ = {"TTS_FISH_CONTROL_URL": "http://127.0.0.1:8311/",
                   "TTS_FISH_CONTROL_TOKEN": "f" * 32}
        self.assertEqual(fish_control(environ), ("http://127.0.0.1:8311", "f" * 32))

    def test_partial_or_blank_config_is_none(self):
        token = "f" * 32
        self.assertIsNone(fish_control({}))
        self.assertIsNone(fish_control({"TTS_FISH_CONTROL_URL": "http://127.0.0.1:8311",
                                       "TTS_FISH_CONTROL_TOKEN": ""}))
        self.assertIsNone(fish_control({"TTS_FISH_CONTROL_URL": " ", "TTS_FISH_CONTROL_TOKEN": token}))

    def test_control_helpers_maps_each_engine_to_its_helper(self):
        environ = {"TTS_MOVA_CONTROL_URL": "http://127.0.0.1:8301",
                   "TTS_MOVA_CONTROL_TOKEN": "h" * 32,
                   "TTS_FISH_CONTROL_URL": "http://127.0.0.1:8311",
                   "TTS_FISH_CONTROL_TOKEN": "f" * 32}
        self.assertEqual(control_helpers(environ),
                         {"mova-tts": ("http://127.0.0.1:8301", "h" * 32),
                          "fish-speech-uk": ("http://127.0.0.1:8311", "f" * 32)})

    def test_control_helpers_skips_unconfigured_engines(self):
        environ = {"TTS_FISH_CONTROL_URL": "http://127.0.0.1:8311",
                   "TTS_FISH_CONTROL_TOKEN": "f" * 32}
        self.assertEqual(control_helpers(environ),
                         {"fish-speech-uk": ("http://127.0.0.1:8311", "f" * 32)})
        self.assertEqual(control_helpers({}), {})


class ForwardControlTest(unittest.TestCase):
    """forward_control(): the helper's status and JSON pass through; a helper
    that is down or speaks non-JSON degrades to a 502 error payload."""

    def test_happy_path_proxies_status_and_payload(self):
        calls = []
        def fetch(url, token, timeout):
            calls.append((url, token, timeout))
            return 202, b'{"ok": true, "active": false}'
        status, payload = forward_control("http://127.0.0.1:8301/", "h" * 32, "load", fetch=fetch)
        self.assertEqual((status, payload), (202, {"ok": True, "active": False}))
        self.assertEqual(calls, [("http://127.0.0.1:8301/load", "h" * 32, 10)])

    def test_helper_down_is_502(self):
        def fetch(url, token, timeout):
            raise OSError("connection refused")
        status, payload = forward_control("http://127.0.0.1:8301", "h" * 32, "unload", fetch=fetch)
        self.assertEqual(status, 502)
        self.assertIn("error", payload)

    def test_non_json_body_is_502(self):
        status, payload = forward_control("http://127.0.0.1:8301", "h" * 32, "load",
                                          fetch=lambda *args: (200, b"<html>busy</html>"))
        self.assertEqual(status, 502)
        self.assertIn("error", payload)


def agent_server(controls):
    """AgentHandler on a loopback server with the attributes main() would set
    (no tts/storage roles, runtime still preparing), plus the per-engine
    control helper config ({engine: (url, token)})."""
    handler = type("TestAgentHandler", (AgentHandler, BaseHTTPRequestHandler), {})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.token, server.allowed = "t" * 32, {"127.0.0.1", "::1"}
    server.runtime, server.controls = None, controls
    server.node_id, server.name, server.roles = "node-id", "node", []
    server.storage, server.started = Path("missing-storage"), time.monotonic()
    server.formats, server.hardware_encoders = [], []
    server.transcode_lock, server.tts_state, server.tts_error = threading.Lock(), "disabled", None
    return server


class AgentModelControlTest(LoopbackServerTest):
    """Node API /model/{engine}/load|unload routes and the health flag."""

    def setUp(self):
        self.server = self.serve(agent_server({"mova-tts": ("http://127.0.0.1:8301", "h" * 32),
                                               "fish-speech-uk": ("http://127.0.0.1:8311", "f" * 32)}))

    def test_load_forwards_to_the_helper(self):
        calls = []
        def fetch(url, token, timeout):
            calls.append((url, token, timeout))
            return 202, b'{"ok": true, "active": true}'
        with mock.patch("src.cluster.cluster_agent.http_post", fetch):
            status, payload = http_call("POST", self.url + "/model/mova-tts/load", "t" * 32)
        self.assertEqual((status, payload), (202, {"ok": True, "active": True}))
        self.assertEqual(calls, [("http://127.0.0.1:8301/load", "h" * 32, 10)])

    def test_unload_forwards_to_the_helper(self):
        def fetch(url, token, timeout):
            self.assertEqual(url, "http://127.0.0.1:8301/unload")
            return 200, b'{"ok": true, "active": false}'
        with mock.patch("src.cluster.cluster_agent.http_post", fetch):
            status, payload = http_call("POST", self.url + "/model/mova-tts/unload", "t" * 32)
        self.assertEqual((status, payload), (200, {"ok": True, "active": False}))

    def test_helper_down_is_502(self):
        def fetch(url, token, timeout):
            raise OSError("connection refused")
        with mock.patch("src.cluster.cluster_agent.http_post", fetch):
            status, payload = http_call("POST", self.url + "/model/mova-tts/unload", "t" * 32)
        self.assertEqual(status, 502)
        self.assertIn("error", payload)

    def test_fish_load_forwards_to_the_fish_helper(self):
        calls = []
        def fetch(url, token, timeout):
            calls.append((url, token, timeout))
            return 202, b'{"ok": true, "active": true}'
        with mock.patch("src.cluster.cluster_agent.http_post", fetch):
            status, payload = http_call("POST", self.url + "/model/fish-speech-uk/load", "t" * 32)
        self.assertEqual((status, payload), (202, {"ok": True, "active": True}))
        self.assertEqual(calls, [("http://127.0.0.1:8311/load", "f" * 32, 10)])

    def test_unknown_engine_is_404(self):
        status, payload = http_call("POST", self.url + "/model/supertonic/load", "t" * 32)
        self.assertEqual((status, payload), (404, {"error": "Engine is not managed on this node"}))

    def test_managed_engine_without_helper_is_404(self):
        server = self.serve(agent_server({"mova-tts": ("http://127.0.0.1:8301", "h" * 32)}))
        base = f"http://127.0.0.1:{server.server_address[1]}"
        status, payload = http_call("POST", base + "/model/fish-speech-uk/load", "t" * 32)
        self.assertEqual((status, payload), (404, {"error": "No model control helper for this engine"}))

    def test_unknown_action_is_404(self):
        self.assertEqual(http_call("POST", self.url + "/model/mova-tts/reboot", "t" * 32)[0], 404)

    def test_wrong_token_is_403(self):
        # Bodyless: the agent's shared authorized() 403 path (like /transcode's)
        # predates model control and does not drain request bodies.
        self.assertEqual(http_call("POST", self.url + "/model/mova-tts/load", "wrong", body=None)[0], 403)

    def test_health_reports_managed_engines_only_when_configured(self):
        status, health = http_call("GET", self.url + "/health", "t" * 32)
        self.assertEqual((status, health["managed_engines"]),
                         (200, ["mova-tts", "fish-speech-uk"]))
        bare = self.serve(agent_server({}))
        base = f"http://127.0.0.1:{bare.server_address[1]}"
        self.assertEqual(http_call("POST", base + "/model/mova-tts/load", "t" * 32)[0], 404)
        status, health = http_call("GET", base + "/health", "t" * 32)
        self.assertEqual(status, 200)
        self.assertNotIn("managed_engines", health)


if __name__ == "__main__":
    unittest.main()
