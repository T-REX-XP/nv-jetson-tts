"""Run upstream Audiobooker rendering, cache, effects and mixing on our two devices."""

import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root

from src.engines.audiobooker_adapter import Coordinator, DialogueAdapter, NarratorAdapter


SCENE = [
    {"type": "narration", "text": "За вікном кружляв сніг, а в старому будинку потріскували дрова у каміні."},
    {"type": "dialogue", "character": "Олена", "delivery": "curious, happy", "text": "Невже ти справді повернувся? Я чекала на тебе весь вечір."},
    {"type": "dialogue", "character": "Андрій", "delivery": "thoughtful", "text": "Так. Дорога була довгою, та нарешті я вдома."},
    {"type": "narration", "text": "Олена усміхнулася й тихо поставила на стіл дві чашки гарячого чаю."},
    {"type": "dialogue", "character": "Олена", "delivery": "warm", "text": "Сідай біля вогню. Розкажи мені все по порядку."},
    {"type": "dialogue", "character": "Андрій", "delivery": "thoughtful", "text": "Спочатку послухай, що сталося вчора на вокзалі."},
]


def test_assets(out, rate):
    """Create modest procedural cues solely for the mixer validation."""
    assets = out / "sfx"
    assets.mkdir(exist_ok=True)
    rng = np.random.default_rng(42)
    t = np.arange(rate*5)/rate
    bed = sum(np.sin(2*np.pi*f*t) for f in (110, 164.81, 220)) * 0.035
    bed *= 0.6 + 0.4 * np.sin(2*np.pi*0.2*t)**2
    sf.write(assets/"test-music.wav", bed, rate)
    crackle = np.zeros(rate*6)
    for frame in rng.integers(0, len(crackle)-400, 90):
        crackle[frame:frame+400] += rng.uniform(-0.2, 0.2, 400) * np.exp(-np.arange(400)/50)
    sf.write(assets/"test-fire.wav", crackle, rate)
    t = np.arange(int(rate*0.8))/rate
    cup = 0.22*(np.sin(2*np.pi*1370*t)+0.4*np.sin(2*np.pi*1920*t))*np.exp(-t*14)
    sf.write(assets/"test-cup.wav", cup, rate)
    return assets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, required=True, help="Audiobooker pinned source checkout")
    parser.add_argument("--base", default="http://192.168.1.153:8098")
    parser.add_argument("--out", type=Path, default=Path("results/cm5/audiobooker"))
    args = parser.parse_args()
    sys.path.insert(0, str(args.checkout.resolve()))
    from audiobooker.config import CastConfig, CharacterVoice
    from audiobooker.effects import EffectRegistry
    from audiobooker.gen import render_segments
    from audiobooker.mix_sfx import mix_chapter

    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    cfg = CastConfig(cast={
        "narrator": CharacterVoice("narrator", kokoro_voice="piper-rknn-medium|mykyta|neutral"),
        "Олена": CharacterVoice("Олена", elevenlabs_voice="liltts-gpu|Siren|happy"),
        "Андрій": CharacterVoice("Андрій", elevenlabs_voice="liltts-gpu|Boyd|thoughtful", effect="room"),
    }, effects={"room": [{"reverb": {"room_size": 0.12, "wet_level": 0.08, "dry_level": 0.92}}]})
    client = Coordinator(args.base, os.environ["TTS_ADMIN_PASSWORD"])
    seg_dir = out / "segments"
    scene_path = out / "segments.json"
    scene_path.write_text(json.dumps(SCENE, indent=2), encoding="utf-8")
    observations = []
    done = threading.Event()

    def monitor():
        while not done.is_set():
            try:
                status = client.state()
                active = [job["prefs"]["engine"] for job in status["jobs"] if job["state"]=="running"]
                observations.append(active)
            except Exception:
                pass
            done.wait(0.15)

    start = time.monotonic()
    thread = threading.Thread(target=monitor, daemon=True)
    thread.start()
    try:
        paths = render_segments(SCENE, seg_dir, cfg, "hybrid", NarratorAdapter(client), DialogueAdapter(client),
                                EffectRegistry(cfg.effects), force=True, workers=4)
    finally:
        done.set()
        thread.join()
    render_seconds = time.monotonic()-start
    dry = np.concatenate([sf.read(path, dtype="float32")[0] for path in paths])
    assert len(paths) == len(SCENE)
    sf.write(out/"dry.wav", dry, cfg.sample_rate)
    assets = test_assets(out,cfg.sample_rate)
    cues = {"ambients": [{"file":"test-fire.wav","start_seg":0,"end_seg":5,"volume":0.18},
                         {"file":"test-music.wav","start_seg":0,"end_seg":5,"volume":0.14}],
            "oneshots":[{"file":"test-cup.wav","segment":3,"offset_ms":1000,"volume":0.22}]}
    (out/"cues.json").write_text(json.dumps(cues, indent=2), encoding="utf-8")
    start = time.monotonic()
    mixed = mix_chapter(seg_dir, scene_path, assets, cues, cfg.sample_rate)
    mix_seconds = time.monotonic()-start
    assert mixed.shape == dry.shape and np.isfinite(mixed).all() and np.max(np.abs(mixed-dry)) > 1e-4
    sf.write(out/"mixed.wav", mixed, cfg.sample_rate)
    calls = len(client.timings)
    start = time.monotonic()
    render_segments(SCENE, seg_dir, cfg, "hybrid", NarratorAdapter(client), DialogueAdapter(client),
                    EffectRegistry(cfg.effects), force=False, workers=4)
    cached_seconds = time.monotonic()-start
    assert len(client.timings) == calls
    report = {"reference_project":"draca-glitch/Audiobooker", "segments":len(paths),
              "roles":list(cfg.cast), "render_seconds":render_seconds, "mix_seconds":mix_seconds,
              "audio_seconds":len(mixed)/cfg.sample_rate, "cached_rerender_seconds":cached_seconds,
              "cached_rerender_calls":len(client.timings)-calls,
              "parallel_nodes_observed":any("liltts-gpu" in row and "piper-rknn-medium" in row for row in observations),
              "test_cue_assets":"original procedural music, fire crackle and cup chime; mixer validation",
              "tts_jobs":client.timings}
    (out/"audiobooker-hardware.json").write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()
