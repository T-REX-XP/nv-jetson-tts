"""On-device verification for OpenSpec change direction-rerun-preserves-overrides.

Runs on the Jetson coordinator against a THROWAWAY test project (the user's
real books are never touched). Verifies:
  1. initial direction works (rules provider)
  2. non-force whole-book re-run is refused (409)
  3. manual cast override is stored
  4. force re-run is accepted and the override survives (pinned cast row)
  5. selective invalidation: an unchanged rendered Narrator clip keeps its
     audio (state stays completed) across the re-run
  6. changed clips (override target) are re-drafted with the new voice
  7. cast_warnings is empty (pinned engine online)
Then archives the test project. Prints a JSON result summary; never prints
the admin password.
"""

import base64
import json
import pathlib
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8098/api/studio"

env_path = pathlib.Path.home() / ".config" / "jetson-tts-bot.env"
password = ""
for line in env_path.read_text(encoding="utf-8").splitlines():
    if line.startswith("TTS_ADMIN_PASSWORD="):
        password = line.split("=", 1)[1].strip().strip('"')
auth = base64.b64encode(f"admin:{password}".encode()).decode()

BOOK = """Філіп і Олена йшли лісом.
— Куди йдемо? — запитала Олена.
— За мною! — відповів Філіп.
— Стій! — крикнув Дмитро.
— Я з вами! — сказала Марта.
Вони зупинилися біля річки.
"""


def call(method, path, body=None, raw=None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(
        BASE + path,
        data=data,
        method=method,
        headers={
            "X-TTS-Admin": "1",
            "Authorization": "Basic " + auth,
            "Content-Type": "application/octet-stream" if raw is not None else "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode() or "{}")


def project(pid):
    status, proj = call("GET", f"/projects/{pid}")
    assert status == 200, proj
    return proj


def wait_ready(pid, timeout=240):
    deadline = time.time() + timeout
    while time.time() < deadline:
        proj = project(pid)
        prod = proj.get("production", {})
        state = prod.get("analysis_state")
        if state == "ready":
            return proj
        if state == "failed":
            raise RuntimeError("direction failed: " + str(prod.get("error")))
        time.sleep(3)
    raise TimeoutError("direction did not finish in time")


def wait_segment(pid, segment_id, want="completed", timeout=300):
    deadline = time.time() + timeout
    while time.time() < deadline:
        proj = project(pid)
        for seg in proj.get("segments", []):
            if seg["id"] == segment_id:
                if seg["state"] == want:
                    return seg
                if seg["state"] == "failed":
                    raise RuntimeError("render failed: " + str(seg.get("error")))
        time.sleep(4)
    raise TimeoutError(f"segment {segment_id} did not reach {want}")


results = {"steps": []}

# 1. Import a throwaway book.
status, resp = call("POST", "/import?filename=verify-rerun.txt", raw=BOOK.encode("utf-8"))
assert status == 200, resp
pid = resp["id"]
results["project"] = pid
results["steps"].append("imported test project")

try:
    # 2. Initial direction with rules.
    status, resp = call("POST", f"/projects/{pid}/direct", {"provider": "rules"})
    assert status == 200, resp
    proj = wait_ready(pid)
    results["steps"].append("initial direction ready")
    cast_first = {r["name"]: r for r in proj["production"].get("cast", [])}
    results["cast_first"] = {n: f'{r["engine"]}:{r["voice"]}' for n, r in cast_first.items()}
    assert "Олена" in cast_first, cast_first.keys()

    # 3. Non-force whole-book re-run must be refused.
    status, resp = call("POST", f"/projects/{pid}/direct", {"provider": "rules"})
    results["non_force_status"] = status
    assert status == 409, (status, resp)
    results["steps"].append("non-force re-run refused with 409")

    # 4. Render one Narrator clip (unchanged across re-runs). Segment ids are
    # regenerated on every re-run, so track it by (chapter_id, ordinal).
    narrator_clip = next(
        s for s in proj["segments"] if s["speaker"] == "Narrator" and s["state"] == "draft"
    )
    narrator_key = (narrator_clip["chapter_id"], narrator_clip["ordinal"])
    status, resp = call("POST", f"/projects/{pid}/render", {"segment_id": narrator_clip["id"]})
    assert status == 200 and resp.get("queued") == 1, resp
    wait_segment(pid, narrator_clip["id"], "completed")
    results["steps"].append("narrator clip rendered to completed")

    # 5. Manual cast override for Олена — deliberately DIFFERENT from her
    # automatic assignment (holos-cuda:female-mezzo-young-light) so the
    # re-run must visibly change her clips.
    status, resp = call(
        "POST",
        f"/projects/{pid}/cast",
        {"speaker": "Олена", "engine": "piper-medium", "voice": "tetiana", "speed": 1.0},
    )
    assert status == 200, resp
    results["steps"].append("cast override stored")

    # 6. Force re-run.
    status, resp = call("POST", f"/projects/{pid}/direct", {"provider": "rules", "force": True})
    assert status == 200, resp
    proj = wait_ready(pid)
    results["steps"].append("force re-run ready")

    # 7. Assertions.
    prod = proj["production"]
    cast_now = {r["name"]: r for r in prod.get("cast", [])}
    olena = cast_now.get("Олена", {})
    results["olena_after"] = {
        "engine": olena.get("engine"),
        "voice": olena.get("voice"),
        "pinned": olena.get("pinned"),
    }
    assert olena.get("engine") == "piper-medium", olena
    assert olena.get("voice") == "tetiana", olena
    assert olena.get("pinned") is True, olena
    results["steps"].append("override survived re-run (pinned)")

    assert prod.get("cast_warnings") == [], prod.get("cast_warnings")
    results["steps"].append("cast_warnings empty (engine online)")

    segments = proj["segments"]
    narrator_now = next(
        s for s in segments if (s["chapter_id"], s["ordinal"]) == narrator_key
    )
    results["narrator_clip_state"] = narrator_now["state"]
    assert narrator_now["state"] == "completed", narrator_now
    results["steps"].append("unchanged rendered clip kept its audio (selective invalidation)")

    olena_clips = [s for s in proj["segments"] if s["speaker"] == "Олена"]
    results["olena_clip_states"] = sorted({s["state"] for s in olena_clips})
    results["olena_clip_voices"] = sorted(
        {f'{s["prefs"]["engine"]}:{s["prefs"]["voice"]}' for s in olena_clips}
    )
    assert all(s["prefs"]["engine"] == "piper-medium" for s in olena_clips), olena_clips
    assert all(s["prefs"]["voice"] == "tetiana" for s in olena_clips), olena_clips
    results["steps"].append("override target clips carry the pinned voice")

    results["ok"] = True
except Exception as error:  # noqa: BLE001
    results["ok"] = False
    results["error"] = f"{type(error).__name__}: {error}"
finally:
    status, resp = call("POST", f"/projects/{pid}/archive", {"archived": True})
    results["archive_status"] = status

print(json.dumps(results, ensure_ascii=False, indent=2))
