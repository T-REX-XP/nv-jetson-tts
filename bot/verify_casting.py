"""E2E verification: UI-saved casting config changes the next direction run without restart.

Run on the Jetson (python3). Uses the admin API only — the same calls the
Studio Casting tab makes. Prints a JSON verdict and exits 0/1.
"""
import base64
import json
import pathlib
import sys
import time
import urllib.request

BASE = "http://127.0.0.1:8098"
ENV = pathlib.Path.home() / ".config/jetson-tts-bot.env"
FIXTURE = pathlib.Path.home() / "nv-jetson-tts-research/results/direction-benchmark/fixtures/pronoun-turns.json"


def admin_auth():
    for line in ENV.read_text().splitlines():
        if line.startswith("TTS_ADMIN_PASSWORD="):
            password = line.split("=", 1)[1].strip().strip('"')
            token = base64.b64encode(f"admin:{password}".encode()).decode()
            return {"Authorization": f"Basic {token}", "X-TTS-Admin": "1"}
    raise SystemExit("admin password not found")


HEADERS = admin_auth()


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
    results[name] = {"ok": bool(ok), "detail": detail}


try:
    # 1. GET casting: endpoint alive, config initially absent.
    status, doc = call("GET", "/api/studio/casting")
    check("get_casting", status == 200 and "catalog" in doc and "engines" in doc,
          f"status={status} engines={doc.get('engines')}")
    had_config = doc.get("config") is not None

    # 2. PUT casting: pin Сорока to piper-medium:tetiana (valid catalog pair).
    pin = {"weights": {"tier": 2.0, "distinct": 3.0, "gender": 1.5},
           "overrides": {"characters": {"Сорока": {"engine": "piper-medium", "voice": "tetiana"}}},
           "narrator": None}
    status, saved = call("PUT", "/api/studio/casting", pin)
    check("put_casting", status == 200 and saved.get("ok") is True, f"status={status}")

    # 2b. Invalid config must be rejected with 400 and not persisted.
    bad = {"weights": {"tier": -1}, "overrides": {}, "narrator": None}
    status, err = call("PUT", "/api/studio/casting", bad)
    check("reject_negative_weight", status == 400, f"status={status} body={err}")

    # 3. Import a scratch book from the pronoun-turns fixture text.
    fixture = json.loads(FIXTURE.read_text())
    lines = []
    for chapter in fixture["book"]["chapters"]:
        for clip in chapter["clips"]:
            lines.append(clip["text"])
    body = "\n".join(lines).encode("utf-8")
    status, imported = call("POST", "/api/studio/import?filename=e2e-casting.txt", body)
    project_id = imported["id"] if isinstance(imported, dict) else imported
    check("import", status == 200 and bool(project_id), f"status={status} id={project_id}")

    # 4. Run direction with the rules provider (uses the injected casting).
    status, _ = call("POST", f"/api/studio/projects/{project_id}/direct",
                     {"provider": "rules"}, timeout=60)
    check("direct_start", status in (200, 202), f"status={status}")

    project = None
    for _ in range(60):
        time.sleep(2)
        status, project = call("GET", f"/api/studio/projects/{project_id}")
        state = (project.get("production") or {}).get("analysis_state")
        if state in ("ready", "failed"):
            break
    state = (project.get("production") or {}).get("analysis_state")
    check("direction_ready", state == "ready", f"state={state} err={(project.get('production') or {}).get('error')}")

    # 5. The pinned character must use the pinned engine/voice.
    cast = (project.get("production") or {}).get("cast") or []
    row = next((c for c in cast if c.get("name") == "Сорока"), None)
    check("pin_applied", bool(row) and row.get("engine") == "piper-medium" and row.get("voice") == "tetiana",
          f"cast_row={row}")

    # 6. Gender evidence for the project is exposed on GET /casting.
    status, doc = call("GET", "/api/studio/casting")
    evidence = doc.get("evidence") or []
    mine = next((e for e in evidence if e.get("project_id") == project_id), None)
    check("evidence_listed", bool(mine) and any(c.get("name") == "Сорока" for c in (mine or {}).get("cast", [])),
          f"entries={len(evidence)}")

    # 7. Persistence across reload is covered by rust tests; here verify GET
    # returns the saved config exactly.
    check("config_roundtrip", (doc.get("config") or {}).get("overrides", {}).get("characters", {}).get("Сорока", {}).get("voice") == "tetiana",
          f"config={doc.get('config')}")
finally:
    # Cleanup: neutral config (defaults, no pins) and archive the scratch project.
    try:
        neutral = {"weights": {"tier": 2.0, "distinct": 3.0, "gender": 1.5},
                   "overrides": {"characters": {}}, "narrator": None}
        call("PUT", "/api/studio/casting", neutral)
    except Exception as error:  # noqa: BLE001
        results["cleanup_config"] = {"ok": False, "detail": str(error)}
    try:
        if project_id:
            call("POST", f"/api/studio/projects/{project_id}/archive", {"archived": True})
            results["cleanup_project"] = {"ok": True, "detail": project_id}
    except Exception as error:  # noqa: BLE001
        results["cleanup_project"] = {"ok": False, "detail": str(error)}

ok = all(v["ok"] for v in results.values())
print(json.dumps({"ok": ok, "had_prior_config": had_config, "results": results},
                 ensure_ascii=False, indent=1))
sys.exit(0 if ok else 1)
