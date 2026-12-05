"""Shapes for shape collages (heart, circle, star, text) as polygon rings.

A shape is a list of closed rings in mm; it is filled with the even-odd rule so
holes (e.g. in "0" or "8") work. The same rings drive the export mask, the
preview clip path and the layout.
"""

from __future__ import annotations

import math
import shutil
import subprocess
from dataclasses import dataclass
from functools import lru_cache

import numpy as np

from .units import MM_PER_INCH  # noqa: F401  (kept for callers converting units)

SHAPES = {"heart": "Herz", "circle": "Kreis", "star": "Stern", "text": "Text / Zahl"}

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
]


@dataclass(frozen=True)
class ShapeSpec:
    name: str = "heart"
    text: str = "2027"

    def to_dict(self) -> dict:
        return {"name": self.name, "text": self.text}

    @classmethod
    def from_dict(cls, d: dict | None) -> "ShapeSpec | None":
        if not d:
            return None
        return cls(str(d.get("name", "heart")), str(d.get("text", "2027")))

    @property
    def label(self) -> str:
        if self.name == "text":
            return f"„{self.text}“"
        return SHAPES.get(self.name, self.name)


Ring = np.ndarray  # (k, 2) float, normalised to 0..1 inside the shape's box


def _normalise(rings: list[np.ndarray]) -> tuple[list[Ring], float]:
    pts = np.concatenate(rings)
    x0, y0 = pts.min(axis=0)
    x1, y1 = pts.max(axis=0)
    w, h = x1 - x0, y1 - y0
    return [np.column_stack(((r[:, 0] - x0) / w, (r[:, 1] - y0) / h)) for r in rings], float(w / h)


def _heart() -> list[np.ndarray]:
    t = np.linspace(0, 2 * math.pi, 240, endpoint=False)
    x = 16 * np.sin(t) ** 3
    y = 13 * np.cos(t) - 5 * np.cos(2 * t) - 2 * np.cos(3 * t) - np.cos(4 * t)
    return [np.column_stack((x, -y))]


def _circle() -> list[np.ndarray]:
    t = np.linspace(0, 2 * math.pi, 180, endpoint=False)
    return [np.column_stack((np.cos(t), np.sin(t)))]


def _star(points: int = 5, inner: float = 0.5) -> list[np.ndarray]:
    k = np.arange(points * 2)
    r = np.where(k % 2 == 0, 1.0, inner)
    a = -math.pi / 2 + k * math.pi / points
    return [np.column_stack((r * np.cos(a), r * np.sin(a)))]


def find_font() -> str | None:
    for path in FONT_CANDIDATES:
        try:
            with open(path, "rb"):
                return path
        except OSError:
            continue
    if shutil.which("fc-match"):
        try:
            out = subprocess.run(
                ["fc-match", "-f", "%{file}", "sans:bold"], capture_output=True, text=True, timeout=5
            ).stdout.strip()
            if out:
                return out
        except (OSError, subprocess.SubprocessError):
            pass
    return None


def _text(text: str) -> list[np.ndarray]:
    import cv2
    from PIL import Image, ImageDraw, ImageFont

    text = text.strip() or "?"
    size = 400
    path = find_font()
    font = ImageFont.truetype(path, size) if path else ImageFont.load_default(size)
    l, t, r, b = font.getbbox(text)
    img = Image.new("L", (r - l + 40, b - t + 40), 0)
    ImageDraw.Draw(img).text((20 - l, 20 - t), text, font=font, fill=255)
    arr = (np.asarray(img) > 127).astype(np.uint8)
    contours, _ = cv2.findContours(arr, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    rings = []
    for c in contours:
        if cv2.contourArea(c) < 30:
            continue
        approx = cv2.approxPolyDP(c, 0.8, True).reshape(-1, 2).astype(float)
        if len(approx) >= 3:
            rings.append(approx)
    return rings or _circle()


@lru_cache(maxsize=32)
def unit_shape(spec: ShapeSpec) -> tuple[tuple[Ring, ...], float]:
    """Rings normalised to the unit box, and the shape's aspect ratio (w/h)."""
    if spec.name == "circle":
        raw = _circle()
    elif spec.name == "star":
        raw = _star()
    elif spec.name == "text":
        raw = _text(spec.text)
    else:
        raw = _heart()
    rings, aspect = _normalise(raw)
    return tuple(rings), aspect


def shape_aspect(spec: ShapeSpec) -> float:
    return unit_shape(spec)[1]


def rings_in_box(spec: ShapeSpec, box) -> list[np.ndarray]:
    """Rings in mm for a shape stretched into ``box`` (a Rect)."""
    rings, _ = unit_shape(spec)
    return [np.column_stack((box.x + r[:, 0] * box.w, box.y + r[:, 1] * box.h)) for r in rings]


def rasterize(rings: list[np.ndarray], size: tuple[int, int], origin=(0.0, 0.0), scale: float = 1.0,
              supersample: int = 1) -> np.ndarray:
    """Even-odd raster of the rings. Point p (mm) maps to (p - origin) * scale pixels.

    Returns float32 coverage 0..1 of shape (h, w).
    """
    from PIL import Image, ImageDraw

    w, h = size
    ss = max(1, supersample)
    acc = np.zeros((h * ss, w * ss), dtype=bool)
    for ring in rings:
        pts = [((x - origin[0]) * scale * ss, (y - origin[1]) * scale * ss) for x, y in ring]
        layer = Image.new("1", (w * ss, h * ss), 0)
        ImageDraw.Draw(layer).polygon(pts, fill=1)
        acc ^= np.asarray(layer, dtype=bool)
    cov = acc.astype(np.float32)
    if ss > 1:
        cov = cov.reshape(h, ss, w, ss).mean(axis=(1, 3))
    return cov
