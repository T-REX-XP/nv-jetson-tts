"""Check that relative Markdown links and image references resolve.

Scans every *.md file in the repository for ``[text](target)`` and
``![alt](target)`` links whose target is a relative path, and verifies the
file exists on disk. Fragment-only links and external URLs are skipped.

Usage:
    python scripts/check_doc_links.py

Exits non-zero and prints every broken link when any are found.
"""

import re
import sys
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LINK = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+[^)]*)?\)")
SKIP_PREFIXES = ("http://", "https://", "mailto:", "#")


def iter_markdown():
    for path in sorted(ROOT.rglob("*.md")):
        if ".git" in path.parts:
            continue
        yield path


def main():
    broken = []
    checked = 0
    for path in iter_markdown():
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in LINK.finditer(text):
            target = match.group(1)
            if target.startswith(SKIP_PREFIXES):
                continue
            target = urllib.parse.unquote(target.split("#", 1)[0])
            if not target:
                continue
            checked += 1
            resolved = (path.parent / target).resolve()
            if not resolved.exists():
                broken.append(f"{path.relative_to(ROOT)}: broken link -> {match.group(1)}")
    for line in broken:
        print(line)
    print(f"checked {checked} relative links in {sum(1 for _ in iter_markdown())} markdown files; "
          f"{len(broken)} broken")
    return 1 if broken else 0


if __name__ == "__main__":
    sys.exit(main())
