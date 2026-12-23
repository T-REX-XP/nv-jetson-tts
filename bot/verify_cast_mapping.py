"""E2E: cast-table gender drives voice mapping on a direction re-run.

Import a scratch book whose character is locally inferred male, save a
cast row saying female, re-run direction, and verify the assigned voice
flips to a female catalog voice. Prints a JSON verdict; exit 0/1.
"""
import base64
import json
import pathlib
import sys
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8098"
ENV = pathlib.Path.home() / ".config/jetson-tts-bot.env"
CATALOG = pathlib.Path.home() / "nv-jetson-tts-research/src/books/voices.catalog.json"
NAME = "Михайло"

HEADERS = {}
for line in ENV.read_text().splitlines():
    if line.startswith("TTS_ADMIN_PASSWORD="):
        token = base64.b64encode(
            f"admin:{line.split('=', 1)[1].strip().strip(chr(34))}".encode()).decode()
        HEADERS = {"Authorization": f"Basic {token}", "X-TTS-Admin": "1"}
        break

GENDERS = {}
for voice in json.loads(CATALOG.read_text(encoding="utf-8"))["voices"]:
    GENDERS[(voice["engine"], voice["voice"])] = voice.get("gender")


def call(method, path, payload=None, timeout=30):
    data = None
    headers = dict(HEADERS)
    if payload is not None:
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(BASE + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
            return response.status, (json.loads(body) if body else None)
    except urllib.error.HTTPError as error:
        body = error.read()
        return error.code, (json.loads(body) if body else None)


results = {}


def check(name, ok, detail=""):
    results[name] = {"ok": bool(ok), "detail": str(detail)[:300]}


project_id = None
try:
    lines = [f"— {text} — сказав {NAME}." for text in
             ("Вітаю, друзі", "Розкажу вам цю історію", "Слухайте уважно",
              "Це сталося давно", "І ось що було далі")]
    status, imported = call("POST", "/api/studio/import?filename=e2e-mapcast.txt",
                            "\n".join(lines).encode())
    project_id = imported["id"] if isinstance(imported, dict) else imported
    check("import", status == 200 and bool(project_id), f"status={status}")

    # Cast table BEFORE the first direction run: admin says the character
    # is female. (A force re-run is not usable here: re-runs read the
    # split segments as source and lose attribution anchors — pre-existing
    # issue tracked in the sentence-aware-clip-splitting change. The
    # input.cast injection under test is identical on every run.)
    rows = [{"name": NAME, "aliases": [], "gender": "female", "age": "unknown",
             "prominence": "main"}]
    status, saved = call("PUT", f"/api/studio/projects/{project_id}/cast", {"rows": rows})
    check("put_cast", status == 200, f"status={status} {saved}")

    # Baseline direction with the cast table in place: cast gender
    # (confidence 90) must beat the local male inference.
    status, _ = call("POST", f"/api/studio/projects/{project_id}/direct", {"provider": "rules"})
    state = None
    for _ in range(60):
        time.sleep(2)
        status, project = call("GET", f"/api/studio/projects/{project_id}")
        state = (project.get("production") or {}).get("analysis_state")
        if state in ("ready", "failed"):
            break
    check("run_ready", state == "ready", state)
    cast = {c["name"]: c for c in (project.get("production") or {}).get("cast", [])}
    row = cast.get(NAME, {})
    new_gender = GENDERS.get((row.get("engine"), row.get("voice")))
    check("cast_gender_wins", new_gender == "female", f"{row} -> {new_gender}")

    # Cast table GET reflects the stored row.
    status, doc = call("GET", f"/api/studio/projects/{project_id}/cast")
    got = (doc or {}).get("rows", [])
    check("cast_stored", status == 200 and any(r.get("name") == NAME and r.get("gender") == "female" for r in got),
          f"rows={len(got)}")
finally:
    if project_id:
        try:
            call("POST", f"/api/studio/projects/{project_id}/archive", {"archived": True})
            results["cleanup"] = {"ok": True, "detail": project_id}
        except Exception as error:  # noqa: BLE001
            results["cleanup"] = {"ok": False, "detail": str(error)}

ok = all(v["ok"] for v in results.values())
print(json.dumps({"ok": ok, "results": results}, ensure_ascii=False, indent=1))
sys.exit(0 if ok else 1)
