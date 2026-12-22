"""Verify concurrent CUDA and RK3588 PCM streams and the finalized WAVs."""

import argparse
import base64
import io
import json
import os
import time
import urllib.request
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://192.168.1.153:8098")
    parser.add_argument("--out", type=Path, default=Path("results/cm5"))
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    auth = "Basic " + base64.b64encode(("admin:" + os.environ["TTS_ADMIN_PASSWORD"]).encode()).decode()
    headers = {"Authorization": auth, "X-TTS-Admin": "1", "Content-Type": "application/json"}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(path, data=None):
        body = json.dumps(data).encode() if data is not None else None
        return opener.open(urllib.request.Request(args.base + path, data=body, headers=headers), timeout=180)

    def state():
        with request("/api/state") as response:
            return json.load(response)

    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        status = state()
        if status["worker_ready"] and status["cm5_online"]:
            break
        time.sleep(0.5)
    assert status["worker_ready"] and status["cm5_online"], "Both nodes must be online"

    text = ("За вікном кружляє сніг, а в старому будинку потріскують дрова в каміні. "
            "Олена усміхнулася й тихо поставила на стіл дві чашки гарячого чаю. "
            "Сідай біля вогню і розкажи мені все по порядку. ") * 6
    ids = {}

    def stream(engine, voice, style):
        start = time.monotonic()
        with request("/api/speech/stream", {"text": text, "prefs": {
                "engine": engine, "voice": voice, "style": style, "format": "wav", "speed": 1.0}}) as response:
            rate = int(response.headers["X-Audio-Sample-Rate"])
            job_id = response.headers["X-Tts-Job-Id"]
            ids[engine] = job_id
            first = response.read(1024)
            first_seconds = time.monotonic() - start
            pcm = first + response.read()
        end = time.monotonic() - start
        assert first and pcm
        with request("/api/jobs/" + job_id + "/audio") as response:
            wav = response.read()
        with wave.open(io.BytesIO(wav), "rb") as audio:
            assert audio.getframerate() == rate and audio.getnchannels() == 1
            assert audio.readframes(audio.getnframes()) == pcm
        (args.out / (engine + "-stream.wav")).write_bytes(wav)
        return {"engine": engine, "job_id": job_id, "sample_rate": rate, "audio_seconds": len(pcm) / (rate * 2),
                "first_pcm_seconds": first_seconds, "elapsed_seconds": end, "pcm_matches_wav": True}

    observations = []
    start = time.monotonic()
    with ThreadPoolExecutor(max_workers=2) as pool:
        cuda = pool.submit(stream, "liltts-gpu", "Siren", "curious")
        npu = pool.submit(stream, "piper-rknn-medium", "mykyta", "neutral")
        while not (cuda.done() and npu.done()):
            current = state()
            running = [job for job in current["jobs"] if job["state"] == "running" and job["id"] in ids.values()]
            observations.append({"seconds": time.monotonic()-start, "running": [job["prefs"]["engine"] for job in running],
                                 "npu": current.get("cm5", {}).get("hardware", {}).get("npu_percent", [])})
            time.sleep(0.2)
        jobs = [cuda.result(), npu.result()]
    overlap = any(set(o["running"]) == {"liltts-gpu", "piper-rknn-medium"} for o in observations)
    assert overlap, "No simultaneous GPU/NPU jobs observed"
    report = {"simultaneous_jobs_observed": overlap, "wall_seconds": time.monotonic()-start,
              "streams": jobs, "observations": observations}
    (args.out / "cluster-smoke.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key,value in report.items() if key != "observations"}, indent=2))


if __name__ == "__main__":
    main()
