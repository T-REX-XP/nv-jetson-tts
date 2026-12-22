"""Verify the deployed book crawler, reader and Studio handoff with an admin account."""
import argparse
import base64
import json
import os
import time
import urllib.request
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="UABooks book or reader URL")
    parser.add_argument("--base", default="http://192.168.1.153:8098")
    parser.add_argument("--timeout", type=int, default=900)
    parser.add_argument("--create-project", action="store_true")
    parser.add_argument("--test-resume", action="store_true")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    auth = "Basic " + base64.b64encode(("admin:" + os.environ["TTS_ADMIN_PASSWORD"]).encode()).decode()
    headers = {"Authorization": auth, "X-TTS-Admin": "1", "Content-Type": "application/json"}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def api(path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(args.base + path, data=data, headers=headers)
        with opener.open(req, timeout=60) as response:
            return json.load(response)

    started = time.monotonic()
    book = api("/api/books", {"url": args.url})["book"]
    path = "/api/books/" + str(book["id"])
    duplicate = api("/api/books", {"url": args.url})["book"]
    assert duplicate["id"] == book["id"]
    if book["state"] in ("paused", "failed"):
        api(path + "/resume", {})
    paused = False
    last = None
    while True:
        detail = api(path)
        book = detail["book"]
        progress = (book["state"], book["pages_done"], book["total_pages"])
        if progress != last:
            print(*progress, flush=True)
            last = progress
        if book["state"] == "failed":
            raise RuntimeError(book["error"])
        if book["state"] == "ready":
            break
        if args.test_resume and not paused and book["pages_done"] >= 3:
            api(path + "/pause", {})
            saved = api(path)["book"]["pages_done"]
            time.sleep(2)
            stopped = api(path)["book"]
            assert stopped["state"] == "paused" and stopped["pages_done"] == saved
            api(path + "/resume", {})
            paused = True
        if time.monotonic() - started > args.timeout:
            raise TimeoutError("Book did not finish downloading")
        time.sleep(2)
    texts = []
    for page in range(1, book["total_pages"] + 1):
        result = api(path + "/pages/" + str(page))
        assert result["page"] == page and result["blocks"]
        texts.extend(block["text"] for block in result["blocks"])
    assert book["total_pages"] == book["pages_done"]
    assert sum(map(len, texts)) == book["chars"]
    result = {
        "id": book["id"], "title": book["title"], "author": book["author"],
        "total_pages": book["total_pages"], "pages_verified": book["pages_done"],
        "characters": book["chars"], "chapter_headings": len(detail["headings"]),
        "cover_present": book["has_cover"], "duplicate_import_same_book": True,
        "pause_resume_verified": paused,
    }
    if args.create_project:
        project = api(path + "/studio", {})["id"]
        assert api(path + "/studio", {})["id"] == project
        studio = api("/api/studio/projects/" + project)
        source_text = " ".join(" ".join(texts).split())
        studio_text = " ".join(" ".join(clip["text"] for clip in studio["segments"]).split())
        assert source_text == studio_text, "Studio text does not match the saved book"
        result.update(project_id=project, studio_chapters=len(studio["chapters"]),
                      studio_clips=len(studio["segments"]), studio_text_matches=True)
    result["seconds"] = round(time.monotonic() - started, 2)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2), flush=True)


if __name__ == "__main__":
    main()
