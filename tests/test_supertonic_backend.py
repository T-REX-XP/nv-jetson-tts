import unittest

from src.engines.supertonic_backend import Supertonic


class SupertonicTextTest(unittest.TestCase):
    def test_ukrainian_low_double_quote(self):
        engine = Supertonic.__new__(Supertonic)
        engine.use_npu = True
        engine.stress = None
        engine.indexer = list(range(65536))
        # This punctuation is absent from the model's character inventory.
        engine.indexer[ord("„")] = -1
        ids = engine.encode("„Е, я то давно знав!“")
        self.assertEqual("".join(chr(index) for index in ids), '<uk>"Е, я то давно знав!"</uk>')


if __name__ == "__main__":
    unittest.main()
