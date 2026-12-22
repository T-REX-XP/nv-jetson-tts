import json
import unittest

from src.books.book_direction import compact, plan_book


class BookDirectionTest(unittest.TestCase):
    def test_explicit_speakers_and_turns_survive_model_error(self):
        source = [
            "Олена підійшла до Дмитра.",
            "— Привіт! — сказала Олена.",
            "— Здоров! — відповів Дмитро.",
            "— Як справи?",
        ]
        data = {"chapters": [{"id": "chapter", "clips": [
            {"id": str(i), "text": text} for i, text in enumerate(source)]}], "npu": True}

        def incorrect_model(prompt):
            batch = json.loads(prompt.split("Dialogue and context: ", 1)[1])
            return json.dumps([{"id": item["id"], "speaker": "Дмитро", "emotion": "neutral"}
                               for item in batch])

        plan = plan_book(data, incorrect_model)
        clips = plan["chapters"][0]["clips"]
        dialogue = [clip for clip in clips if clip["speaker"] != "Narrator"]
        self.assertEqual([clip["speaker"] for clip in dialogue], ["Олена", "Дмитро", "Олена"])
        self.assertEqual(compact(" ".join(clip["text"] for clip in clips)),
                         compact(" ".join(source)))
        self.assertEqual(dialogue[0]["prefs"]["voice"], dialogue[2]["prefs"]["voice"])
        self.assertNotEqual(dialogue[0]["prefs"]["voice"], dialogue[1]["prefs"]["voice"])
        self.assertEqual(plan["model_groups"], 3)

    def test_quality_narration_prefers_supertonic(self):
        source = {"chapters": [{"id": "chapter", "clips": [
            {"id": "1", "text": "Олена прийшла додому."},
            {"id": "2", "text": "— Привіт! — сказала Олена."}]}], "supertonic": True}
        clips = plan_book(source)["chapters"][0]["clips"]
        narrator = next(clip for clip in clips if clip["speaker"] == "Narrator")
        self.assertEqual(narrator["prefs"]["engine"], "supertonic-rknn-v3")
        self.assertEqual(narrator["prefs"]["voice"], "M1")
        self.assertFalse(any(clip["prefs"]["engine"].startswith("piper") for clip in clips))


if __name__ == "__main__":
    unittest.main()
