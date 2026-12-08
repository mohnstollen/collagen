"""Download the CLIP image model for the AI rating (used while building the image)."""

import hashlib
import sys
import urllib.request
from pathlib import Path

# CLIP ViT-B/32 (OpenAI, MIT licence), ONNX export of the Immich project, pinned revision
URL = ("https://huggingface.co/immich-app/ViT-B-32__openai/resolve/"
       "a857c8de2c07bbcfa6646adfcf31b798845afa1e/visual/model.onnx")
SHA256 = "33a3df41ceef21acdf371af00f6dd0456ec1f9eba24d03a7720f9c3734e40859"


def main(target: str) -> None:
    dst = Path(target)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".part")
    h = hashlib.sha256()
    with urllib.request.urlopen(URL, timeout=60) as r, open(tmp, "wb") as f:
        while chunk := r.read(1 << 20):
            h.update(chunk)
            f.write(chunk)
    if h.hexdigest() != SHA256:
        tmp.unlink()
        sys.exit(f"Prüfsumme des KI-Modells stimmt nicht: {h.hexdigest()}")
    tmp.replace(dst)
    print(f"KI-Modell geladen: {dst} ({dst.stat().st_size / 1e6:.0f} MB)")


if __name__ == "__main__":
    main(sys.argv[1])
