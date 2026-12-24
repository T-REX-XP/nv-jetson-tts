"""HTTP client for the fish-speech sidecar (RK3588 CPU batch lane).

The sidecar (src/cluster/fishspeech_sidecar.py) streams the worker's own NDJSON
event protocol back over HTTP; this adapter presents it to the worker's render
handler exactly like the local engines: `rate`, `max_chars`, and a `stream()`
generator yielding float32 samples in [-1, 1]. Registration is skipped when
`available()` cannot reach /health with the shared token.

At the measured median RTF 44.04 (results/fishspeech/rtf-cm5.json) the gaps
between audio events are minutes long (the first byte follows the reference
prefill plus the first 256-token decode block, ~19 min at ~0.49 tokens/s), so
the read timeout is 2 h, not the mova client's 30 min. `max_chars` bounds one
request per part: the sidecar's iterative generation re-pays the prompt prefill
per internal chunk anyway, so larger parts cost nothing extra and keep the
inter-part pauses rare.
"""
import base64
import json
import urllib.request

import numpy as np

FISH_VOICES = ("tetiana",)  # the bundled reference prompt (a mova-tts tetiana render)


class FishSpeechSidecar:
    """HTTP client for the fish-speech sidecar (batch lane): dual-AR LLaMA +
    firefly-gan VQGAN on the CM5 CPU, streaming the worker's own NDJSON event
    protocol back."""

    rate = 44100
    max_chars = 1000  # one request per part; the sidecar chunks text itself

    def __init__(self, url, token, timeout=7200):
        self.url, self.token, self.timeout = url.rstrip("/"), token, timeout

    @staticmethod
    def available(url, token):
        # Empty compose passthroughs (${VAR:-}) count as unset: skip cleanly
        # instead of raising ValueError on a relative "/health" URL.
        if not url or not token:
            return False
        try:
            request = urllib.request.Request(url.rstrip("/") + "/health",
                                             headers={"Authorization": "Bearer " + token})
            with urllib.request.urlopen(request, timeout=3) as response:
                return response.status == 200
        except (OSError, ValueError):
            return False

    def close(self):
        pass

    def stream(self, text, speaker=None, speed=1.0, **_):
        if speed != 1.0:
            raise ValueError("fish-speech supports its native speech speed")
        request = urllib.request.Request(
            self.url + "/render", method="POST",
            data=json.dumps({"text": text, "voice": speaker}).encode(),
            headers={"Authorization": "Bearer " + self.token,
                     "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=self.timeout) as response:
            for line in response:
                event = json.loads(line)
                if event["type"] == "audio":
                    pcm = base64.b64decode(event["pcm"])
                    yield np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32767.0
                elif event["type"] == "error":
                    raise RuntimeError(event.get("message", "fish-speech sidecar render failed"))
                elif event["type"] == "done":
                    return
