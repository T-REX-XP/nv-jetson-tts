"""Exercise book import, cast, mixed-engine render, export and live CUDA PCM."""

import argparse
import base64
import io
import json
import os
import time
import urllib.request
import wave
import zipfile
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="http://127.0.0.1:8098")
    parser.add_argument("--out", type=Path, default=Path("results/studio-nano"))
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    auth = "Basic " + base64.b64encode(("admin:" + os.environ["TTS_ADMIN_PASSWORD"]).encode()).decode()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def request(path, data=None, raw=False):
        body = (data if raw else json.dumps(data).encode()) if data is not None else None
        headers = {"Authorization": auth, "X-TTS-Admin": "1",
                   "Content-Type": "application/octet-stream" if raw else "application/json"}
        return opener.open(urllib.request.Request(args.base + path, data=body, headers=headers), timeout=180)

    def api(path, data=None, raw=False):
        with request(path, data, raw) as response:
            return json.load(response)

    def wait_for(path, condition, limit=180):
        until = time.monotonic() + limit
        while time.monotonic() < until:
            value = api(path)
            if condition(value):
                return value
            time.sleep(1)
        raise TimeoutError(path)

    book = io.BytesIO()
    with zipfile.ZipFile(book, "w") as archive:
        archive.writestr("META-INF/container.xml", '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="book.opf"/></rootfiles></container>')
        archive.writestr("book.opf", '''<package xmlns="http://www.idpf.org/2007/opf"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
            <dc:title>Зимовий вечір · Studio demo</dc:title><dc:creator>Тестова оповідь</dc:creator></metadata><manifest>
            <item id="second" href="b.xhtml" media-type="application/xhtml+xml"/><item id="first" href="a.xhtml" media-type="application/xhtml+xml"/></manifest>
            <spine><itemref idref="first"/><itemref idref="second"/></spine></package>''')
        archive.writestr("a.xhtml", '<html><body><h1>Повернення</h1><p>За вікном кружляв сніг.</p><p>— Як добре, що ти вдома! — сказала Олена.</p></body></html>')
        archive.writestr("b.xhtml", '<html><body><h1>Вогонь</h1><p>— Сідай біля вогню, — прошепотів Андрій.</p></body></html>')
    result = api("/api/studio/import?filename=demo.epub", book.getvalue(), raw=True)
    project_id = result["id"]
    path = "/api/studio/projects/" + project_id
    data = api(path)
    assert [chapter["title"] for chapter in data["chapters"]] == ["Повернення", "Вогонь"]
    assert data["author"] == "Тестова оповідь"
    suggested = api(path + "/suggest", {})["suggested"]
    assert suggested == 2, suggested
    data = api(path)
    assert any(clip["speaker"] == "Андрій" and clip["prefs"]["style"] == "whispers" for clip in data["segments"])
    assert any(clip["speaker"] == "Олена" and clip["prefs"]["style"] == "excited" for clip in data["segments"])
    # One short clip tests the optional Holos fallback and mixed-liltts/Holos export.
    clip = data["segments"][-1]
    api("/api/studio/segments/" + clip["id"], {"text": clip["text"], "speaker": clip["speaker"],
        "prefs": {"engine": "holos-int8", "voice": "male-bass-adult-ringing", "style": "neutral", "speed": 1.0, "format": "wav"}})
    count = api(path + "/render", {})["queued"]
    assert count == len(data["segments"])
    print(f"Queued {count} clips for {project_id}", flush=True)
    rendered = wait_for(path, lambda p: all(c["state"] in {"completed", "failed", "cancelled"} for c in p["segments"]))
    assert all(c["state"] == "completed" for c in rendered["segments"]), [(c["state"], c["error"]) for c in rendered["segments"]]
    with request("/api/studio/segments/" + clip["id"] + "/audio") as response:
        wav = response.read()
    with wave.open(io.BytesIO(wav), "rb") as audio:
        assert audio.getframerate() == 24000 and audio.getnchannels() == 1 and audio.getnframes() > 0
    (args.out / "studio-clip.wav").write_bytes(wav)
    api(path + "/export", {})
    exported = wait_for(path, lambda p: p["export_state"] in {"ready", "failed"})
    assert exported["export_state"] == "ready", exported["export_error"]
    with request(path + "/audio") as response:
        m4b = response.read()
    assert b"ftyp" in m4b[:32]
    (args.out / "studio-book.m4b").write_bytes(m4b)
    print("Chaptered M4B downloaded", flush=True)

    text = ("Ласкаво просимо до нашого дому. Сьогодні чудовий день, щоб випити чаю і почитати книжку. "
            "За вікном іде сніг, а в кімнаті тихо горить вогонь. ") * 4
    start = time.monotonic()
    payload = {"text": text, "prefs": {"engine": "liltts-gpu", "voice": "Siren", "style": "neutral", "speed": 1.0, "format": "wav"}}
    with request("/api/speech/stream", payload) as response:
        assert response.headers["X-Audio-Format"] == "pcm_s16le"
        stream_id = response.headers["X-Tts-Job-Id"]
        first = response.read(1024)
        first_seconds = time.monotonic() - start
        assert first
        pcm = first + response.read()
        stream_seconds = time.monotonic() - start
    wait_for("/api/state", lambda p: any(j["id"] == stream_id and j["state"] == "completed" for j in p["jobs"]))
    with request("/api/jobs/" + stream_id + "/audio") as response:
        final = response.read()
    with wave.open(io.BytesIO(final), "rb") as audio:
        assert audio.getframerate() == 24000
        assert pcm == audio.readframes(audio.getnframes()), "stream and finished WAV PCM differ"
    assert first_seconds < stream_seconds
    (args.out / "cuda-live-stream.wav").write_bytes(final)
    report = {"project_id": project_id, "clips": count, "suggested": suggested,
              "duration_seconds": sum(c["duration"] for c in rendered["segments"]),
              "synthesis_seconds": sum(c["seconds"] for c in rendered["segments"]),
              "m4b_bytes": len(m4b), "stream_job": stream_id, "stream_bytes": len(pcm),
              "stream_audio_seconds": len(pcm) / 48000, "stream_first_audio_seconds": first_seconds,
              "stream_completion_seconds": stream_seconds, "stream_pcm_matches_wav": True}
    (args.out / "studio-smoke.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
