import unittest
from pathlib import Path
from unittest import mock

try:
    from src.engines import rk_piper
except ImportError:
    rk_piper = None  # onnxruntime not installed (minimal CI environment)


@unittest.skipIf(rk_piper is None, "onnxruntime not installed")
class PiperOptionalTest(unittest.TestCase):
    def test_module_imports_without_piper_tts(self):
        # rk_piper must import even when piper-tts is excluded from the image.
        self.assertTrue(hasattr(rk_piper, "StreamingPiper"))

    def test_clear_error_when_piper_tts_missing(self):
        with mock.patch.object(rk_piper, "PiperVoice", None):
            with self.assertRaises(RuntimeError) as context:
                rk_piper.StreamingPiper("enc.onnx", "dec.rknn", Path("cfg.json"))
            self.assertIn("piper-tts", str(context.exception))


if __name__ == "__main__":
    unittest.main()
