from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))


def make_photo(path: Path, size=(1200, 800), color=(200, 120, 60), orientation=None, date=None, icc=None, blur=False):
    """Write a synthetic photo with a pattern so sharpness can be measured."""
    w, h = size
    rng = np.random.default_rng(abs(hash((path.name, size))) % (2**32))
    yy, xx = np.mgrid[0:h, 0:w]
    base = np.zeros((h, w, 3), dtype=np.float32)
    base[...] = color
    checker = (((xx // 40) + (yy // 40)) % 2).astype(np.float32)
    base += checker[..., None] * 40 - 20
    base += rng.normal(0, 6, size=base.shape)
    img = Image.fromarray(np.clip(base, 0, 255).astype(np.uint8), "RGB")
    if blur:
        from PIL import ImageFilter

        img = img.filter(ImageFilter.GaussianBlur(8))
    exif = Image.Exif()
    if orientation:
        exif[0x0112] = orientation
    if date:
        exif.get_ifd(0x8769)[0x9003] = date
    kwargs = {}
    if icc:
        kwargs["icc_profile"] = icc
    fmt = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".heic": "HEIF", ".webp": "WEBP"}[path.suffix.lower()]
    if fmt == "JPEG":
        kwargs["quality"] = 92
    img.save(path, fmt, exif=exif.tobytes(), **kwargs)
    return path


@pytest.fixture
def photo_dir(tmp_path):
    d = tmp_path / "Collage_Januar"
    d.mkdir()
    make_photo(d / "a_quer.jpg", (4032, 3024), (180, 90, 60), date="2026:01:05 10:00:00")
    make_photo(d / "b_hoch.jpg", (3024, 4032), (60, 120, 180), date="2026:01:02 12:00:00")
    make_photo(d / "c_quer.jpg", (4000, 2250), (90, 160, 90), date="2026:01:09 08:00:00")
    make_photo(d / "d_whatsapp.jpg", (1600, 1200), (200, 200, 80), date="2026:01:03 18:00:00")
    make_photo(d / "e_hoch.png", (1800, 2400), (160, 80, 160))
    return d
