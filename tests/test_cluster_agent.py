import argparse
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.cluster.cluster_agent import detect_roles, env_int, registration, resolve_roles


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


if __name__ == "__main__":
    unittest.main()
