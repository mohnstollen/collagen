"""Write flatpak/python-deps.json: the Python wheels the Flatpak installs.

Flatpak builds offline, so every wheel is listed with URL and SHA-256.
PySide6 and numpy come with io.qt.PySide.BaseApp and are not listed.
Packages are installed with --no-deps: dependencies that are only needed
for features Collagen does not use (huggingface_hub for tokenizers, sympy
and protobuf for onnxruntime's tools) stay out of the package.

    python3 tools/make_flatpak_deps.py

After changing PINS or the runtime's Python version, run it again and
rebuild (see flatpak/README.md).
"""

from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

PYTHON = "cp313"  # org.kde.Platform 6.10 (freedesktop 25.08)
PINS = {
    "pillow": "13.0.0",
    "pillow-heif": "1.9.0",
    "opencv-python-headless": "4.14.0.94",
    "imagehash": "5.0.3",
    "pywavelets": "1.10.0",  # imagehash
    "scipy": "1.18.1",  # imagehash
    "onnxruntime": "1.32.0",  # KI-Bewertung, Suche im Fotoarchiv
    "flatbuffers": "26.12.11",  # onnxruntime
    "tokenizers": "1.0.0",  # Suche im Fotoarchiv (Text)
}


def pick(files: list[dict]) -> dict:
    def ok(name: str) -> bool:
        if not name.endswith(".whl"):
            return False
        _, _, rest = name[:-4].partition("-")
        tags = rest.split("-")[-3:]
        py, abi, plat = tags
        if plat != "any" and "x86_64" not in plat:
            return False
        if plat != "any" and "manylinux" not in plat:
            return False
        if abi == "abi3":
            return True
        return PYTHON in py.split(".") or py in ("py3", "py2.py3")

    good = [f for f in files if ok(f["filename"])]
    if not good:
        raise SystemExit(f"kein passendes Wheel: {[f['filename'] for f in files]}")
    return good[0]


def main() -> None:
    sources = []
    for name, version in PINS.items():
        with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{version}/json") as r:
            data = json.load(r)
        f = pick(data["urls"])
        sources.append({"type": "file", "url": f["url"], "sha256": f["digests"]["sha256"]})
        print(f["filename"], file=sys.stderr)
    names = " ".join(Path(s["url"]).name for s in sources)
    module = {
        "name": "python-deps",
        "buildsystem": "simple",
        "build-commands": [
            "pip3 install --no-index --no-deps --no-build-isolation --prefix=${FLATPAK_DEST} " + names
        ],
        "sources": sources,
    }
    out = Path(__file__).resolve().parent.parent / "flatpak" / "python-deps.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(module, indent=2) + "\n", encoding="utf-8")
    print(out, file=sys.stderr)


if __name__ == "__main__":
    main()
