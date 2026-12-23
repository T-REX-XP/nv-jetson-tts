"""Smoke test for the mova-tts sidecar: render one clip through /render.

Usage (from the CM5 host, or anywhere that can reach the sidecar):
    python scripts/smoke-mova-sidecar.py --out /tmp/mova-smoke.wav

Reads TTS_MOVA_SIDECAR_URL (default http://127.0.0.1:8300) and
TTS_MOVA_TOKEN (required). Verifies /health, renders a fixed Ukrainian clip
and writes it as a 24 kHz WAV, printing duration and synthesis time.
"""
import argparse
import base64
import json
import os
import urllib.request
import wave

CLIP = "Доброго дня! Це перевірка рушія мова: коротке речення для швидкого тесту."


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.environ.get("TTS_MOVA_SIDECAR_URL", "http://127.0.0.1:8300"))
    parser.add_argument("--token", default=os.environ.get("TTS_MOVA_TOKEN", ""))
    parser.add_argument("--voice", default="tetiana")
    parser.add_argument("--out", default="/tmp/mova-smoke.wav")
    args = parser.parse_args()
    if not args.token:
        raise SystemExit("Set TTS_MOVA_TOKEN (or pass --token)")

    def call(path, payload=None):
        request = urllib.request.Request(
            args.url.rstrip("/") + path,
            data=json.dumps(payload).encode() if payload is not None else None,
            headers={"Authorization": "Bearer " + args.token,
                     "Content-Type": "application/json"},
            method="POST" if payload is not None else "GET")
        return urllib.request.urlopen(request, timeout=600)

    with call("/health") as health:
        info = json.load(health)
    print("health:", json.dumps(info, ensure_ascii=False))

    pcm, rate, synthesis_seconds = b"", 24000, None
    with call("/render", {"text": CLIP, "voice": args.voice}) as response:
        rate = int(response.headers.get("X-Audio-Sample-Rate", rate))
        for line in response:
            event = json.loads(line)
            if event["type"] == "audio":
                pcm += base64.b64decode(event["pcm"])
            elif event["type"] == "done":
                synthesis_seconds = event["synthesis_seconds"]
    if not pcm:
        raise SystemExit("Sidecar produced no audio")

    with wave.open(args.out, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(pcm)
    print(f"clip: {len(CLIP)} chars, {len(pcm) // 2 / rate:.2f} s audio at {rate} Hz, "
          f"synthesis {synthesis_seconds:.1f} s -> {args.out}")


if __name__ == "__main__":
    main()
