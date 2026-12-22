import unittest

from src.engines.supertonic_stress import UkrainianStress


class UkrainianStressTest(unittest.TestCase):
    def test_explicit_marks_are_preserved(self):
        dictionary = {"замок": "за́мок", "Микита": "Мики́та"}
        stress = UkrainianStress(stressifier=lambda word: dictionary.get(word, word))
        self.assertEqual(stress.annotate("Микита бачить замо́к, а там замок."),
                         "Мики́та бачить замо́к, а там за́мок.")


if __name__ == "__main__":
    unittest.main()
