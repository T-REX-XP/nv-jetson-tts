"""Local book direction and Audiobooker soundtrack production on the CM5."""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

AMBIENCE = {"none", "forest", "night", "market", "quiet"}
EFFECTS = {"none", "birds", "dog", "footsteps", "rustle", "splash", "clap"}
MAX_ARCHIVE = 96 * 1024 * 1024


def direct_book(data, model):
    with tempfile.TemporaryDirectory() as work:
        source = Path(work) / "input.json"
        output = Path(work) / "output.json"
        source.write_bytes(data)
        command = [sys.executable, str(Path(__file__).with_name("book_direction.py")),
                   "--input", str(source), "--output", str(output)]
        if (model / "qwen2.5-1.5b.rkllm").is_file():
            command += ["--rkllm", str(model)]
        subprocess.run(command, timeout=900, check=True)
        return output.read_bytes()


def mix_book(archive, output, assets):
    import numpy as np
    import soundfile as sf
    from audiobooker.config import DEFAULT_GAPS
    from audiobooker.mix_sfx import mix_chapter
    from audiobooker.text import pick_gap

    rate = 24000
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        with zipfile.ZipFile(archive) as package:
            members = package.infolist()
            if (len(members) > 2001 or sum(x.file_size for x in members) > MAX_ARCHIVE
                    or len({x.filename for x in members}) != len(members)):
                raise ValueError("Invalid book archive")
            for entry in members:
                if not re.fullmatch(r"manifest\.json|[0-9]{4}\.wav", entry.filename):
                    raise ValueError("Invalid archive entry")
                with package.open(entry) as src, (root / entry.filename).open("wb") as dst:
                    shutil.copyfileobj(src, dst)
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        clips = manifest["clips"]
        if not clips or len(clips) > 2000 or len(members) != len(clips) + 1:
            raise ValueError("Invalid clip count")
        sound = manifest["sound"]
        gains = {key: float(sound[key]) for key in ("music", "ambience", "effect")}
        if not all(0 <= gain <= 1 for gain in gains.values()):
            raise ValueError("Invalid mix gains")
        segments = [{"text": clip["text"], "character": clip["speaker"],
                     "type": "narration" if clip["speaker"] == "Narrator" else "dialogue"}
                    for clip in clips]
        cues = {"ambients": [], "oneshots": []}
        start = 0
        previous = "none"
        for i, clip in enumerate(clips):
            if clip["ambient"] not in AMBIENCE or clip["effect"] not in EFFECTS:
                raise ValueError("Unknown sound cue")
            path = root / f"{i:04d}.wav"
            audio, sr = sf.read(path, dtype="float32")
            if sr != rate or audio.ndim != 1 or not audio.size or not np.isfinite(audio).all():
                raise ValueError("Invalid clip audio")
            gap = pick_gap(segments[i], segments[i+1] if i+1 < len(segments) else None,
                           segments[i-1] if i else None, DEFAULT_GAPS)
            # Existing speech outputs already include brief end padding.
            audio = np.pad(audio, (0, int(rate * gap * 0.6)))
            sf.write(path, audio, rate)
            if clip["ambient"] != previous:
                if previous != "none":
                    cues["ambients"].append({"file": previous + ".wav", "start_seg": start,
                                             "end_seg": i-1, "volume": gains["ambience"]})
                previous, start = clip["ambient"], i
            if clip["effect"] != "none":
                cues["oneshots"].append({"file": clip["effect"] + ".wav", "segment": i,
                                        "offset_ms": max(0, min(5000, int(clip["offset_ms"]))),
                                        "volume": gains["effect"]})
        if previous != "none":
            cues["ambients"].append({"file": previous + ".wav", "start_seg": start,
                                     "end_seg": len(clips)-1, "volume": gains["ambience"]})
        cues["ambients"].append({"file": "music.wav", "start_seg": 0,
                                 "end_seg": len(clips)-1, "volume": gains["music"]})
        for cue in cues["ambients"] + cues["oneshots"]:
            if not (assets / cue["file"]).is_file():
                raise ValueError("Sound asset unavailable: " + cue["file"])
        segments_path = root / "segments.json"
        segments_path.write_text(json.dumps(segments, ensure_ascii=False), encoding="utf-8")
        mixed = mix_chapter(root, segments_path, assets, cues, rate)
        sf.write(output, mixed, rate)
        return len(mixed)
