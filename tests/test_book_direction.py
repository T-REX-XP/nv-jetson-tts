import json
import os
import unittest
from unittest import mock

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


class RequestCastingTest(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    def book(self):
        source = [
            "Олена підійшла до вікна.",
            "— Привіт! — сказала Олена.",
            "— Здоров! — відповів Філіп.",
        ]
        return {"chapters": [{"id": "chapter", "clips": [
            {"id": str(i), "text": text} for i, text in enumerate(source)]}],
            "engines": ["liltts-gpu", "supertonic-rknn-v3", "holos-cuda"]}

    def test_request_overrides_flow_into_plan(self):
        data = self.book()
        data["casting"] = {"overrides": {
            "narrator": {"engine": "holos-cuda", "voice": "male-baritone-mature-warm"},
            "characters": {"Олена": {"engine": "supertonic-rknn-v3", "voice": "F3"}}}}
        plan = plan_book(data)
        cast = {row["name"]: (row["engine"], row["voice"]) for row in plan["cast"]}
        self.assertEqual(cast["Narrator"], ("holos-cuda", "male-baritone-mature-warm"))
        self.assertEqual(cast["Олена"], ("supertonic-rknn-v3", "F3"))
        for clip in plan["chapters"][0]["clips"]:
            self.assertEqual((clip["prefs"]["engine"], clip["prefs"]["voice"]),
                             cast[clip["speaker"]])


if __name__ == "__main__":
    unittest.main()
