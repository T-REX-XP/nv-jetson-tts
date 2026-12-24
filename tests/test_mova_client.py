"""MovaSidecar.available must tolerate empty/garbage compose passthroughs."""
import unittest

from src.cluster.mova_client import MovaSidecar


class MovaAvailableTest(unittest.TestCase):
    def test_empty_passthroughs_are_unavailable(self):
        self.assertFalse(MovaSidecar.available("", ""))
        self.assertFalse(MovaSidecar.available("", "token"))
        self.assertFalse(MovaSidecar.available("http://127.0.0.1:8300", ""))

    def test_garbage_url_is_unavailable_not_a_crash(self):
        self.assertFalse(MovaSidecar.available("not a url", "token"))


if __name__ == "__main__":
    unittest.main()
