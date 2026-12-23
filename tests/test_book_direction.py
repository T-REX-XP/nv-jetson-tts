import json
import os
import unittest
from unittest import mock

from src.books.book_direction import compact, plan_book
from src.books.voice_registry import CAST_GENDER_CONFIDENCE, load_catalog


def voice_gender(engine, voice):
    for row in load_catalog()["voices"]:
        if row["engine"] == engine and row["voice"] == voice:
            return row["gender"]
    raise AssertionError(f"voice not in catalog: {engine}:{voice}")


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
            "— Як справи? — запитала Галя.",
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

    def test_request_weights_beat_env_weights(self):
        with mock.patch.dict(os.environ, {"TTS_VOICE_MAP_W_DISTINCT": "0"}):
            env_only = {row["name"]: (row["engine"], row["voice"])
                        for row in plan_book(self.book())["cast"]}
            data = self.book()
            data["casting"] = {"weights": {"distinct": 3.0}}
            request = {row["name"]: (row["engine"], row["voice"])
                       for row in plan_book(data)["cast"]}
        self.assertEqual(env_only["Олена"], env_only["Галя"])
        self.assertNotEqual(request["Олена"], request["Галя"])

    def test_request_narrator_beats_env_pin(self):
        data = self.book()
        data["casting"] = {"narrator": {"engine": "holos-cuda",
                                        "voice": "male-bass-adult-ringing"}}
        with mock.patch.dict(os.environ, {"TTS_NARRATOR_VOICE": "liltts-gpu:Boyd"}):
            plan = plan_book(data)
        cast = {row["name"]: (row["engine"], row["voice"]) for row in plan["cast"]}
        self.assertEqual(cast["Narrator"], ("holos-cuda", "male-bass-adult-ringing"))

    def test_request_narrator_null_keeps_env_pin(self):
        data = self.book()
        data["casting"] = {"narrator": None}
        with mock.patch.dict(os.environ, {"TTS_NARRATOR_VOICE": "holos-cuda:male-bass-adult-ringing"}):
            plan = plan_book(data)
        cast = {row["name"]: (row["engine"], row["voice"]) for row in plan["cast"]}
        self.assertEqual(cast["Narrator"], ("holos-cuda", "male-bass-adult-ringing"))

    def test_invalid_request_casting_raises(self):
        bad_castings = [
            {"weights": {"tier": "high"}}, {"weights": {"gender": -2}},
            {"weights": {"unknown_key": 1}}, {"narrator": "M1"},
            {"narrator": {"engine": "holos-cuda"}},
        ]
        for bad in bad_castings:
            data = self.book()
            data["casting"] = bad
            with self.assertRaises(ValueError, msg=repr(bad)):
                plan_book(data)


class CastDirectionTest(unittest.TestCase):
    """data["cast"] (book cast table) is advisory input to registry casting."""

    def setUp(self):
        self.env = mock.patch.dict(os.environ, {}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    def book(self):
        source = [
            "Олена підійшла до вікна.",
            "— Привіт! — сказала Олена.",
            "— Здоров! — відповів Філіп.",
            "— Як справи? — запитала Галя.",
        ]
        return {"chapters": [{"id": "chapter", "clips": [
            {"id": str(i), "text": text} for i, text in enumerate(source)]}],
            "engines": ["liltts-gpu", "supertonic-rknn-v3", "holos-cuda"]}

    def test_cast_gender_flows_into_plan(self):
        data = self.book()
        data["cast"] = [{"name": "Філіп", "gender": "female"}]
        plan = plan_book(data)
        cast = {row["name"]: row for row in plan["cast"]}
        self.assertEqual((cast["Філіп"]["gender"], cast["Філіп"]["gender_method"]),
                         ("female", "cast"))
        self.assertEqual(cast["Філіп"]["gender_confidence"], CAST_GENDER_CONFIDENCE)
        self.assertEqual(voice_gender(cast["Філіп"]["engine"], cast["Філіп"]["voice"]), "female")
        for clip in plan["chapters"][0]["clips"]:
            if clip["speaker"] == "Філіп":
                self.assertEqual((clip["prefs"]["engine"], clip["prefs"]["voice"]),
                                 (cast["Філіп"]["engine"], cast["Філіп"]["voice"]))

    def test_request_override_beats_cast_table(self):
        data = self.book()
        data["cast"] = [{"name": "Філіп", "gender": "female"}]
        data["casting"] = {"overrides": {"characters": {"Філіп": {"gender": "male"}}}}
        cast = {row["name"]: row for row in plan_book(data)["cast"]}
        self.assertEqual((cast["Філіп"]["gender"], cast["Філіп"]["gender_method"]),
                         ("male", "override"))

    def test_cast_alias_matches_role(self):
        data = self.book()
        data["cast"] = [{"name": "Пилип Охріменко", "aliases": ["Філіп"], "gender": "female"}]
        cast = {row["name"]: row for row in plan_book(data)["cast"]}
        self.assertEqual((cast["Філіп"]["gender"], cast["Філіп"]["gender_method"]),
                         ("female", "cast"))

    def test_cast_age_biases_plan_voice(self):
        baseline = {row["name"]: (row["engine"], row["voice"])
                    for row in plan_book(self.book())["cast"]}
        self.assertEqual(baseline["Філіп"], ("liltts-gpu", "Boyd"))
        data = self.book()
        data["cast"] = [{"name": "Філіп", "gender": "male", "age": "mature"}]
        cast = {row["name"]: (row["engine"], row["voice"]) for row in plan_book(data)["cast"]}
        self.assertEqual(cast["Філіп"], ("holos-cuda", "male-baritone-mature-warm"))
        self.assertEqual(cast["Олена"], baseline["Олена"])

    def test_invalid_cast_ignored_and_legacy_unchanged(self):
        baseline = plan_book(self.book())
        for junk in ("yes", 5, {"Філіп": "female"}, [],
                     [None, 7, {"gender": "female"}, {"name": ""},
                      {"name": "Філіп", "gender": "dragon", "age": 42}]):
            data = self.book()
            data["cast"] = junk
            self.assertEqual(plan_book(data), baseline, msg=repr(junk))


if __name__ == "__main__":
    unittest.main()
