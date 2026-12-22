"""Package a bounded group of normalized Studio clips for Audiobooker."""
import json
import re
import sys
import zipfile
from pathlib import Path


manifest, directory, archive = map(Path, sys.argv[1:])
data = json.loads(manifest.read_text(encoding="utf-8"))
with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED) as package:
    package.write(manifest, "manifest.json")
    for i, clip in enumerate(data["clips"]):
        if not re.fullmatch(r"[a-f0-9]{32}", clip["id"]):
            raise ValueError("Invalid Studio clip ID")
        package.write(directory / (clip["id"] + ".wav"), f"{i:04d}.wav")
