"""Run AI Storyteller's chapter renderer and ambience mixer with local board voices."""

import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path

import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))  # repository root

from src.benchmarks.benchmark_audiobooker import SCENE, test_assets
from src.engines.audiobooker_adapter import Coordinator


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, required=True)
    parser.add_argument("--base", default="http://192.168.1.153:8098")
    parser.add_argument("--out", type=Path, default=Path("results/cm5/storyteller"))
    args = parser.parse_args()
    sys.path.insert(0, str(args.checkout.resolve()/"webapp"))
    import core

    client = Coordinator(args.base, os.environ["TTS_ADMIN_PASSWORD"])
    outputs = {}
    # The upstream project normally uses Voicebox. Adapt its three profile,
    # generation and download calls while retaining its real render/mix logic.
    def profile(name, spec):
        return "|".join((spec["engine"],spec["voice"],spec["style"]))
    def generate(profile_id, text, engine, timeout=900):
        samples, rate = client.stream(text, profile_id)
        key = uuid.uuid4().hex
        outputs[key] = (samples,rate)
        return key,len(samples)/rate
    def download(key, dest):
        samples,rate = outputs.pop(key)
        sf.write(dest,samples,rate)
    core.ensure_profile = profile
    core.generate_line = generate
    core.download_audio = download
    narrator = {"engine":"piper-rknn-medium","voice":"mykyta","style":"neutral"}
    cast = {"Олена":{"engine":"liltts-gpu","voice":"Siren","style":"happy"},
            "Андрій":{"engine":"liltts-gpu","voice":"Boyd","style":"thoughtful"}}
    lines = [core.Line(item.get("character"),item["text"]) for item in SCENE]
    args.out.mkdir(parents=True,exist_ok=True)
    assets = test_assets(args.out,24000)
    start = time.monotonic()
    result = core.render_book(lines,cast,narrator,args.out/"segments",args.out/"mixed.wav",
                              ambience=(assets/"test-fire.wav",0.0,0.0))
    elapsed = time.monotonic()-start
    audio = sf.info(str(result.out_path))
    assert audio.frames>0 and result.line_count==len(lines)
    report = {"reference_project":"Ahmad1765/ai-storyteller","render_seconds":elapsed,
              "duration_seconds":audio.duration,"segments":result.line_count,
              "roles":3,"adapter":"local distributed TTS, manually attributed scene",
              "tts_jobs":client.timings}
    (args.out/"storyteller-hardware.json").write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
