"""Install a pinned Ukrainian stress dictionary without the Stanza dependency."""
import argparse
import hashlib
import json
import tempfile
import urllib.request
import zipfile
from pathlib import Path


def install(root):
    root = Path(root)
    target = root / "stress"
    if target.is_dir():
        return
    with tempfile.TemporaryDirectory(dir=root) as work:
        work = Path(work)
        destination = work / "packages"
        destination.mkdir()
        provenance = []
        for package, version, pattern in [
            ("ukrainian-word-stress", "2.1.0", "py3-none-any.whl"),
            ("marisa-trie", "1.4.2", "manylinux_2_24_aarch64.manylinux_2_28_aarch64.whl"),
        ]:
            with urllib.request.urlopen(f"https://pypi.org/pypi/{package}/{version}/json", timeout=30) as response:
                release = json.load(response)
            file = next(item for item in release["urls"] if item["filename"].endswith(pattern)
                        and (package != "marisa-trie" or "cp312-cp312" in item["filename"]))
            with urllib.request.urlopen(file["url"], timeout=90) as response:
                data = response.read()
            if hashlib.sha256(data).hexdigest() != file["digests"]["sha256"]:
                raise ValueError(f"{package} wheel checksum mismatch")
            wheel = work / file["filename"]
            wheel.write_bytes(data)
            with zipfile.ZipFile(wheel) as archive:
                archive.extractall(destination)
            provenance.append({"name": package, "version": version, "filename": file["filename"],
                               "sha256": file["digests"]["sha256"], "source": file["url"]})
        (destination / "stress-provenance.json").write_text(json.dumps(provenance, indent=2))
        destination.rename(target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    install(args.root)
