import argparse
import unittest

from src.cluster.cluster_agent import registration


def make_args(port=8099, advertise=None):
    return argparse.Namespace(name="node", roles=["tts"], port=port,
                              advertise_port=advertise, exporter_port=None)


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
