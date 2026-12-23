"""E2E: review queue populates on re-run and corrections persist.

Uses a throwaway copy of the real book text (results/full-book/source.txt
shape: one paragraph per line). Verifies: direction -> force re-run fills
the review queue -> correcting an item survives a second re-run.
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
BOOK = pathlib.Path.home() / "nv-jetson-tts-research/results/full-book/source.txt"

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
        with urllib.request.urlopen(request, timeout=120) as response:
            body = response.read()
            try:
                return response.status, json.loads(body)
            except Exception:
                return response.status, body.decode("utf-8", "replace")[:300]
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")[:300]


results = {}


def check(name, ok, detail=""):
    results[name] = {"ok": bool(ok), "detail": str(detail)[:300]}


def direct_and_wait(pid, force):
    call("POST", f"/api/studio/projects/{pid}/direct",
         {"provider": "rules", "force": True} if force else {"provider": "rules"})
    for _ in range(90):
        time.sleep(2)
        status, project = call("GET", f"/api/studio/projects/{pid}")
        state = (project.get("production") or {}).get("analysis_state")
        if state in ("ready", "failed"):
            return project
    return project


project_id = None
try:
    body = BOOK.read_bytes()
    status, imported = call("POST", "/api/studio/import?filename=e2e-review.txt", body,
                            raw=True, ct="application/octet-stream")
    project_id = imported["id"] if isinstance(imported, dict) else None
    check("import", status == 200 and bool(project_id), f"status={status}")

    project = direct_and_wait(project_id, force=False)
    check("baseline_ready", (project.get("production") or {}).get("analysis_state") == "ready",
          (project.get("production") or {}).get("error"))

    project = direct_and_wait(project_id, force=True)
    status, review = call("GET", f"/api/studio/projects/{project_id}/review")
    items = review.get("items", []) if isinstance(review, dict) else []
    check("queue_populated", status == 200 and len(items) > 0,
          f"status={status} items={len(items)}")

    pending = next((i for i in items if i.get("status") == "pending"), None)
    check("has_pending", pending is not None, str(pending)[:160] if pending else "none")

    # Correct the first pending item to a real cast character (the narrator).
    corrected_to = "Оповідач"
    status, resp = call(
        "POST",
        f"/api/studio/projects/{project_id}/review/{pending['chapter_id']}/{pending['source_id']}/correct",
        {"speaker": corrected_to})
    check("correct_ok", status == 200, f"status={status} {resp}")

    project = direct_and_wait(project_id, force=True)
    status, review = call("GET", f"/api/studio/projects/{project_id}/review")
    items = review.get("items", []) if isinstance(review, dict) else []
    mine = next((i for i in items if i["chapter_id"] == pending["chapter_id"]
                 and i["source_id"] == pending["source_id"]), None)
    check("correction_survives_rerun",
          bool(mine) and mine.get("status") == "corrected" and mine.get("corrected_speaker") == corrected_to,
          str(mine)[:200])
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
