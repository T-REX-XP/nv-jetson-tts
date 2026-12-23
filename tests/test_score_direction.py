import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from src.benchmarks.score_direction import (load_fixture, main, primary_pieces,
                                             primary_speaker_map, score_plan)
from src.books.voice_registry import load_catalog

CATALOG = [
    {"engine": "eng", "voice": "v-f", "gender": "female"},
    {"engine": "eng", "voice": "v-m", "gender": "male"},
]


def piece(source_id, speaker, method="rules", emotion="neutral", engine="eng", voice="v-f"):
    return {"source_id": source_id, "text": f"text-{source_id}", "speaker": speaker,
            "emotion": emotion, "method": method,
            "prefs": {"engine": engine, "voice": voice, "style": "neutral", "speed": 1.0, "format": "wav"}}


def plan(*pieces):
    return {"chapters": [{"id": "ch1", "clips": list(pieces)}]}


class ScorePlanTest(unittest.TestCase):
    def test_perfect_plan(self):
        fixture = {"gold": {
            "c1": {"speaker": "Narrator"},
            "c2": {"speaker": "Олена", "emotion": "neutral", "gender": "female"},
            "c3": {"speaker": "Дмитро", "emotion": "angry", "gender": "male"},
        }}
        plan_doc = plan(
            piece("c1", "Narrator", method="narration"),
            piece("c2", "Narrator", method="narration"),
            piece("c2", "Олена", emotion="neutral", voice="v-f"),
            piece("c3", "Дмитро", emotion="angry", voice="v-m"),
        )
        metrics = score_plan(plan_doc, fixture, CATALOG)
        self.assertEqual(metrics["speaker_accuracy"], 1.0)
        self.assertEqual(metrics["cast_consistency"], 1.0)
        self.assertEqual(metrics["gender_mapping_correctness"], 1.0)
        self.assertEqual(metrics["emotion_accuracy"], 1.0)
        self.assertEqual(metrics["disagreements"], [])
        self.assertEqual(metrics["clips_scored"], 3)

    def test_swapped_speakers(self):
        fixture = {"gold": {"c1": {"speaker": "Олена"}, "c2": {"speaker": "Дмитро"}}}
        metrics = score_plan(plan(piece("c1", "Дмитро"), piece("c2", "Олена")), fixture, CATALOG)
        self.assertEqual(metrics["speaker_accuracy"], 0.0)
        self.assertEqual(metrics["disagreements"], [
            {"source_id": "c1", "gold_speaker": "Олена", "plan_speaker": "Дмитро"},
            {"source_id": "c2", "gold_speaker": "Дмитро", "plan_speaker": "Олена"},
        ])

    def test_split_cast(self):
        fixture = {"gold": {
            "c1": {"speaker": "Олена"}, "c2": {"speaker": "Олена"}, "c3": {"speaker": "Дмитро"},
        }}
        plan_doc = plan(piece("c1", "Олена"), piece("c2", "Оленка"), piece("c3", "Дмитро"))
        metrics = score_plan(plan_doc, fixture, CATALOG)
        # Олена is split across two plan speakers, Дмитро is consistent: 1 - 1/2.
        self.assertEqual(metrics["cast_consistency"], 0.5)
        self.assertEqual(metrics["speaker_accuracy"], round(2 / 3, 4))

    def test_wrong_gender_mapping(self):
        fixture = {"gold": {
            "c1": {"speaker": "Олена", "gender": "female"},
            "c2": {"speaker": "Дмитро", "gender": "male"},
        }}
        plan_doc = plan(piece("c1", "Олена", voice="v-m"), piece("c2", "Дмитро", voice="v-m"))
        metrics = score_plan(plan_doc, fixture, CATALOG)
        self.assertEqual(metrics["gender_mapping_correctness"], 0.5)

    def test_unknown_catalog_voice_counts_wrong(self):
        fixture = {"gold": {"c1": {"speaker": "Олена", "gender": "female"}}}
        metrics = score_plan(plan(piece("c1", "Олена", voice="no-such-voice")), fixture, CATALOG)
        self.assertEqual(metrics["gender_mapping_correctness"], 0.0)

    def test_real_catalog_voices(self):
        voices = load_catalog()["voices"]
        female = next(v for v in voices if v["gender"] == "female")
        male = next(v for v in voices if v["gender"] == "male")
        fixture = {"gold": {
            "c1": {"speaker": "Олена", "gender": "female"},
            "c2": {"speaker": "Дмитро", "gender": "male"},
        }}
        good = plan(piece("c1", "Олена", engine=female["engine"], voice=female["voice"]),
                    piece("c2", "Дмитро", engine=male["engine"], voice=male["voice"]))
        self.assertEqual(score_plan(good, fixture, voices)["gender_mapping_correctness"], 1.0)
        swapped = plan(piece("c1", "Олена", engine=male["engine"], voice=male["voice"]),
                       piece("c2", "Дмитро", engine=male["engine"], voice=male["voice"]))
        self.assertEqual(score_plan(swapped, fixture, voices)["gender_mapping_correctness"], 0.5)

    def test_missing_gold_source_in_plan_counts_wrong(self):
        fixture = {"gold": {"c1": {"speaker": "Олена"}, "c2": {"speaker": "Дмитро"}}}
        metrics = score_plan(plan(piece("c1", "Олена")), fixture, CATALOG)
        self.assertEqual(metrics["speaker_accuracy"], 0.5)
        self.assertEqual(metrics["disagreements"], [
            {"source_id": "c2", "gold_speaker": "Дмитро", "plan_speaker": None}])

    def test_no_emotion_or_gender_labels_are_null(self):
        fixture = {"gold": {"c1": {"speaker": "Олена"}, "c2": {"speaker": "Дмитро"}}}
        plan_doc = plan(piece("c1", "Олена", emotion="angry"), piece("c2", "Дмитро"))
        metrics = score_plan(plan_doc, fixture, CATALOG)
        self.assertIsNone(metrics["emotion_accuracy"])
        self.assertIsNone(metrics["gender_mapping_correctness"])
        self.assertEqual(metrics["speaker_accuracy"], 1.0)

    def test_emotion_mismatch(self):
        fixture = {"gold": {
            "c1": {"speaker": "Олена", "emotion": "sad"},
            "c2": {"speaker": "Дмитро", "emotion": "angry"},
        }}
        plan_doc = plan(piece("c1", "Олена", emotion="sad"), piece("c2", "Дмитро", emotion="neutral"))
        metrics = score_plan(plan_doc, fixture, CATALOG)
        self.assertEqual(metrics["emotion_accuracy"], 0.5)

    def test_disagreements_capped_at_50(self):
        fixture = {"gold": {f"c{i}": {"speaker": "Олена"} for i in range(60)}}
        plan_doc = plan(*[piece(f"c{i}", "Дмитро") for i in range(60)])
        metrics = score_plan(plan_doc, fixture, CATALOG)
        self.assertEqual(metrics["speaker_accuracy"], 0.0)
        self.assertEqual(len(metrics["disagreements"]), 50)
        self.assertEqual(metrics["clips_scored"], 60)


class PrimaryPiecesTest(unittest.TestCase):
    def test_spoken_piece_wins_over_narration(self):
        plan_doc = plan(
            piece("c1", "Narrator", method="narration"),
            piece("c1", "Олена", method="rules", emotion="excited", voice="v-f"),
        )
        primary = primary_pieces(plan_doc)
        self.assertEqual(primary["c1"]["speaker"], "Олена")
        self.assertEqual(primary["c1"]["emotion"], "excited")
        self.assertEqual(primary["c1"]["prefs"]["voice"], "v-f")
        self.assertEqual(primary_speaker_map(plan_doc), {"c1": "Олена"})

    def test_all_narration_picks_first_piece(self):
        plan_doc = plan(
            piece("c1", "Narrator", method="narration", emotion="neutral"),
            piece("c1", "Narrator", method="narration", emotion="sad"),
        )
        self.assertEqual(primary_pieces(plan_doc)["c1"]["emotion"], "neutral")
        self.assertEqual(primary_speaker_map(plan_doc), {"c1": "Narrator"})

    def test_grouping_by_source_id_across_chapters(self):
        plan_doc = {"chapters": [
            {"id": "ch1", "clips": [piece("c1", "Narrator", method="narration"),
                                    piece("c2", "Олена", method="rules")]},
            {"id": "ch2", "clips": [piece("c2", "Narrator", method="narration"),
                                    piece("c3", "Дмитро", method="attribution")]},
        ]}
        self.assertEqual(primary_speaker_map(plan_doc),
                         {"c1": "Narrator", "c2": "Олена", "c3": "Дмитро"})


class LoadFixtureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def write(self, name, text):
        path = self.dir / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_valid_fixture(self):
        path = self.write("fixture.json", json.dumps(
            {"book": {"chapters": []}, "gold": {"c1": {"speaker": "Narrator"}}}))
        self.assertEqual(load_fixture(path)["gold"], {"c1": {"speaker": "Narrator"}})

    def test_invalid_json(self):
        with self.assertRaises(ValueError):
            load_fixture(self.write("bad.json", "{not json"))

    def test_fixture_not_an_object(self):
        with self.assertRaises(ValueError):
            load_fixture(self.write("list.json", "[1, 2]"))

    def test_missing_gold(self):
        with self.assertRaises(ValueError):
            load_fixture(self.write("nogold.json", "{}"))

    def test_gold_entry_without_speaker(self):
        with self.assertRaises(ValueError):
            load_fixture(self.write("nospeaker.json", json.dumps({"gold": {"c1": {"emotion": "sad"}}})))


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def write(self, name, data):
        path = self.dir / name
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def test_cli_prints_and_writes_metrics(self):
        fixture = self.write("fixture.json", {"gold": {"c1": {"speaker": "Олена"}}})
        plan_path = self.write("plan.json", plan(piece("c1", "Олена")))
        out = self.dir / "out.json"
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            main(["--plan", str(plan_path), "--fixture", str(fixture), "--output", str(out)])
        printed = json.loads(buffer.getvalue())
        self.assertEqual(printed, json.loads(out.read_text(encoding="utf-8")))
        self.assertEqual(printed["speaker_accuracy"], 1.0)
        self.assertEqual(printed["clips_scored"], 1)

    def test_cli_invalid_fixture_exits_nonzero(self):
        plan_path = self.write("plan.json", plan(piece("c1", "Олена")))
        bad = self.dir / "bad.json"
        bad.write_text("{}", encoding="utf-8")
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as raised:
                main(["--plan", str(plan_path), "--fixture", str(bad)])
        self.assertNotEqual(raised.exception.code, 0)


if __name__ == "__main__":
    unittest.main()
