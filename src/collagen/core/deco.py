"""Decoration on the photos: strips of washi tape or pins.

The geometry lives here so that the export (PIL) and the preview (Qt) draw
exactly the same thing. Everything is in mm, relative to the top-left corner of
the unrotated cell; the cell's own rotation is applied by the caller.
The variation (position, angle, colour) is deterministic per photo and place,
so a re-render or a reopened project looks the same.
"""

from __future__ import annotations

import math
import random
import zlib
from dataclasses import dataclass

DECO = {"none": "keine", "tape": "Klebeband", "pin": "Pinnnadeln", "mixed": "Klebeband und Pins"}

#: how far a decoration may stick out of its cell (mm)
DECO_PAD_MM = 16.0

TAPE_COLORS = [  # translucent washi tape
    (238, 226, 190, 205),
    (212, 232, 224, 200),
    (242, 212, 212, 200),
    (220, 222, 240, 200),
    (246, 236, 214, 210),
]
PIN_COLORS = ["#d64541", "#2e86de", "#f0b429", "#27ae60", "#8e44ad", "#f5f5f5"]


@dataclass(frozen=True)
class Tape:
    cx: float
    cy: float
    w: float  # along the strip
    h: float
    angle: float  # degrees, clockwise
    color: tuple[int, int, int, int]


@dataclass(frozen=True)
class Pin:
    cx: float
    cy: float
    r: float
    color: str


def _rng(key: str, index: int) -> random.Random:
    return random.Random(zlib.crc32(f"{key}|{index}".encode()))


def deco_for(width_mm: float, height_mm: float, kind: str, key: str, index: int) -> list[Tape | Pin]:
    """Decoration for one cell of the given size."""
    if kind not in ("tape", "pin", "mixed") or width_mm <= 0 or height_mm <= 0:
        return []
    rng = _rng(key, index)
    if kind == "mixed":
        kind = "pin" if rng.random() < 0.35 else "tape"
    short = min(width_mm, height_mm)
    if kind == "pin":
        r = max(2.2, min(4.2, short * 0.035))
        cx = width_mm / 2 + rng.uniform(-0.12, 0.12) * width_mm
        cy = max(r + 1.5, min(7.0, height_mm * 0.07))
        return [Pin(cx, cy, r, rng.choice(PIN_COLORS))]
    color = rng.choice(TAPE_COLORS)
    w = max(14.0, min(46.0, width_mm * 0.32))
    h = max(6.0, min(12.0, w * 0.27))
    if rng.random() < 0.6 or short < 40:  # one strip across the top edge
        cx = width_mm / 2 + rng.uniform(-0.12, 0.12) * width_mm
        return [Tape(cx, 0.0, w, h, rng.uniform(-8, 8), color)]
    w = max(12.0, min(34.0, short * 0.3))  # two strips over the top corners
    a = 40 + rng.uniform(-6, 6)
    return [
        Tape(w * 0.12, w * 0.12, w, h, -a, color),
        Tape(width_mm - w * 0.12, w * 0.12, w, h, a + rng.uniform(-4, 4), color),
    ]


def tape_polygon(t: Tape, tooth: float = 0.7) -> list[tuple[float, float]]:
    """Outline of a tape strip with torn (zig-zag) short ends, in mm."""
    hw, hh = t.w / 2, t.h / 2
    n = max(3, int(t.h / 1.4))
    right = [(hw + (tooth if k % 2 else 0.0) - tooth / 2, -hh + t.h * k / n) for k in range(n + 1)]
    left = [(-hw + (tooth if k % 2 else 0.0) - tooth / 2, hh - t.h * k / n) for k in range(n + 1)]
    a = math.radians(t.angle)
    ca, sa = math.cos(a), math.sin(a)
    return [(t.cx + x * ca - y * sa, t.cy + x * sa + y * ca) for x, y in right + left]
