import argparse
import os
import unittest
from unittest import mock

from src.cluster.cluster_agent import env_int, registration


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


if __name__ == "__main__":
    unittest.main()
