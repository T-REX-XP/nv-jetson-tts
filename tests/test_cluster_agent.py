import argparse
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.cluster.cluster_agent import (detect_platform, detect_roles, env_int,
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


if __name__ == "__main__":
    unittest.main()
