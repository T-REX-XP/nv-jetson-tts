"""A/B: does a force re-run collapse attribution WITHOUT any cast rows?"""
import base64
import json
import pathlib
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8098"
ENV = pathlib.Path.home() / ".config/jetson-tts-bot.env"
HEADERS = {}
for line in ENV.read_text().splitlines():
    if line.startswith("TTS_ADMIN_PASSWORD="):
        token = base64.b64encode(
            f"admin:{line.split('=', 1)[1].strip().strip(chr(34))}".encode()).decode()
        HEADERS = {"Authorization": f"Basic {token}", "X-TTS-Admin": "1"}


def call(method, path, payload=None, raw=False, ct="application/json"):
    headers = dict(HEADERS)
    headers["Content-Type"] = ct
    if payload is None:
        data = None
    elif raw:
        data = payload
    else:
        data = json.dumps(payload).encode()
    request = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            body = response.read()
            try:
                return response.status, json.loads(body)
            except Exception:
                return response.status, body.decode("utf-8", "replace")[:300]
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")[:300]


NAME = "Михайло"
lines = [f"— {t} — сказав {NAME}." for t in
         ("Вітаю, друзі", "Розкажу вам цю історію", "Слухайте уважно",
          "Це сталося давно", "І ось що було далі")]

status, imported = call("POST", "/api/studio/import?filename=ab-nocast.txt",
                        "\n".join(lines).encode(), raw=True, ct="application/octet-stream")
pid = imported["id"]
print("import:", status, pid)

for label, force in (("baseline", False), ("rerun", True)):
    call("POST", f"/api/studio/projects/{pid}/direct",
         {"provider": "rules", "force": force} if force else {"provider": "rules"})
    state = None
    for _ in range(60):
        time.sleep(2)
        status, project = call("GET", f"/api/studio/projects/{pid}")
        state = (project.get("production") or {}).get("analysis_state")
        if state in ("ready", "failed"):
            break
    cast = (project.get("production") or {}).get("cast") or []
    print(label, state, json.dumps(
        [{c.get("name"): c.get("clips")} for c in cast], ensure_ascii=False))
    segments = project.get("segments") or []
    print(label, "segment texts:", json.dumps(
        [s.get("text", "")[:40] for s in segments[:6]], ensure_ascii=False))

call("POST", f"/api/studio/projects/{pid}/archive", {"archived": True})
print("archived", pid)
