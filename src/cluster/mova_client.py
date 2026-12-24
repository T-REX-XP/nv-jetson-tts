"""HTTP client for the mova-tts sidecar (RK3588 CPU batch lane).

The sidecar (src/cluster/mova_sidecar.py) streams the worker's own NDJSON
event protocol back over HTTP; this adapter presents it to the worker's render
handler exactly like the local engines: `rate`, `max_chars`, and a `stream()`
generator yielding float32 samples in [-1, 1]. Registration is skipped when
`available()` cannot reach /health with the shared token.
"""
import base64
import json
import urllib.request

import numpy as np

MOVA_VOICES = ("tetiana", "mykyta", "oleksa")


class MovaSidecar:
    """HTTP client for the mova-tts sidecar (batch lane): llama.cpp + NeuCodec
    on the CM5 CPU, streaming the worker's own NDJSON event protocol back."""

    rate = 24000
    max_chars = 220  # the sidecar packs sentences itself; one request per piece

    def __init__(self, url, token, timeout=1800):
        self.url, self.token, self.timeout = url.rstrip("/"), token, timeout

    @staticmethod
    def available(url, token):
        # Empty compose passthroughs ({VAR:-}) reach here as ""; urllib raises
        # ValueError ("unknown url type") for those, not OSError.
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
            raise ValueError("mova-tts supports its native speech speed")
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
                    raise RuntimeError(event.get("message", "mova-tts sidecar render failed"))
                elif event["type"] == "done":
                    return
