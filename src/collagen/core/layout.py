"""Automatic layouts.

Gapless kinds: grid, justified mosaic, hero (main photo + others), strip (side by
side). Free kinds: scatter ("Kreuz und quer") and polaroid with rotated, partly
overlapping photos. Shape collages fill a heart, circle, star or text outline.

All geometry is in mm, in the coordinate system of the final format (origin at the
top-left trim corner; the bleed area has negative coordinates).
"""

from __future__ import annotations

import itertools
import math
import random
from dataclasses import dataclass, field, replace

import numpy as np

from .profiles import Zone
from .shapes import ShapeSpec, rasterize, rings_in_box, shape_aspect
from .units import effective_dpi

KINDS = ("grid", "mosaic", "hero", "strip", "scatter", "polaroid", "shape")
AUTO_KINDS = ("grid", "mosaic", "hero")
FREE_KINDS = ("scatter", "polaroid")  # rotated, overlapping photos
KIND_LABELS = {
    "auto": "Automatisch",
    "grid": "Raster",
    "mosaic": "Mosaik",
    "hero": "Hauptbild",
    "strip": "Nebeneinander",
    "scatter": "Kreuz und quer",
    "polaroid": "Polaroid",
    "shape": "Form (Herz …)",
}

# Polaroid card proportions relative to the card width (classic: square photo,
# narrow sides and top, wide bottom edge)
POLAROID_SIDE = 0.052
POLAROID_TOP = 0.065
POLAROID_BOTTOM = 0.25
POLAROID_ASPECT = 1.0 / (POLAROID_TOP + (1 - 2 * POLAROID_SIDE) + POLAROID_BOTTOM)


@dataclass
class Rect:
    x: float
    y: float
    w: float
    h: float

    @property
    def aspect(self) -> float:
        return self.w / self.h if self.h > 0 else 1.0

    @property
    def area(self) -> float:
        return self.w * self.h

    def inset(self, d: float) -> "Rect":
        return Rect(self.x + d, self.y + d, max(0.0, self.w - 2 * d), max(0.0, self.h - 2 * d))

    def transposed(self) -> "Rect":
        return Rect(self.y, self.x, self.h, self.w)

    def to_list(self) -> list[float]:
        return [round(self.x, 4), round(self.y, 4), round(self.w, 4), round(self.h, 4)]

    @classmethod
    def from_list(cls, v) -> "Rect":
        return cls(float(v[0]), float(v[1]), float(v[2]), float(v[3]))


@dataclass
class Cell:
    rect: Rect  # unrotated rectangle; rotation is about its centre
    photo: int  # index into the photo list of the request
    angle: float = 0.0  # degrees, clockwise on screen
    caption: str = ""  # handwritten text on a polaroid card
    adjust: object = None  # adjust.Adjust for the export, None = the style's


@dataclass
class Layout:
    kind: str
    cells: list[Cell]
    score: float = 0.0
    label: str = ""
    frame: str = "plain"  # "plain" or "polaroid"
    shape: ShapeSpec | None = None
    shape_box: Rect | None = None
    penalty: float = 0.0  # extra score term computed by the generator

    def signature(self) -> tuple:
        return tuple(
            sorted(
                (round(c.rect.x, 1), round(c.rect.y, 1), round(c.rect.w, 1), round(c.rect.h, 1), round(c.angle, 1))
                for c in self.cells
            )
        )


@dataclass
class Thresholds:
    green: float = 200.0
    yellow: float = 120.0

    def status(self, dpi: float) -> str:
        if dpi >= self.green:
            return "green"
        if dpi >= self.yellow:
            return "yellow"
        return "red"


@dataclass
class LayoutRequest:
    aspects: list[float]
    pixel_sizes: list[tuple[int, int]]
    area: Rect
    gap: float = 3.0
    border: float = 0.0
    zones: list[Zone] = field(default_factory=list)
    focus: set[int] = field(default_factory=set)
    thresholds: Thresholds = field(default_factory=Thresholds)
    keep_order: bool = False
    columns: int | None = None  # fixed column count for the grid (None = automatic)
    shape: ShapeSpec | None = None  # for kind "shape"
    max_angle: float = 10.0  # rotation range for scatter/polaroid
    faces: list | None = None  # per photo: detected faces (smart crop), see core.faces
    fixed: list = field(default_factory=list)  # locked cells: (photo index, Rect, angle)
    _cut_memo: dict = field(default_factory=dict, repr=False, compare=False)

    def face_cut(self, photo: int, cell_aspect: float) -> float:
        """Share of the faces of ``photo`` that a cell of this aspect must cut off."""
        if not self.faces or not self.faces[photo]:
            return 0.0
        key = (photo, round(cell_aspect, 3))
        v = self._cut_memo.get(key)
        if v is None:
            from .faces import face_cut

            v = self._cut_memo[key] = face_cut(self.aspects[photo], cell_aspect, self.faces[photo])
        return v

    @property
    def n(self) -> int:
        return len(self.aspects)


# ---------------------------------------------------------------- measures


def crop_loss(photo_aspect: float, cell_aspect: float) -> float:
    """Fraction of the photo cut away when it covers a cell of another aspect."""
    if photo_aspect <= 0 or cell_aspect <= 0:
        return 1.0
    r = photo_aspect / cell_aspect
    return 1.0 - min(r, 1.0 / r)


def visible_pixels(pw: int, ph: int, cell_aspect: float) -> tuple[float, float]:
    """Width/height in photo pixels of the region shown in a cell (cover fit, no zoom)."""
    if pw / ph > cell_aspect:
        return ph * cell_aspect, float(ph)
    return float(pw), pw / cell_aspect


def photo_area(rect: Rect, border: float = 0.0, frame: str = "plain") -> Rect:
    """The part of a cell that shows the photo (inside border or polaroid card)."""
    if frame == "polaroid":
        side, top = rect.w * POLAROID_SIDE, rect.w * POLAROID_TOP
        inner_w = rect.w - 2 * side
        inner_h = max(1e-6, min(inner_w, rect.h - top - rect.w * POLAROID_BOTTOM))
        return Rect(rect.x + side, rect.y + top, inner_w, inner_h)
    return rect.inset(border)


def caption_area(rect: Rect) -> Rect:
    """The free strip below the photo of a polaroid card (for the caption)."""
    inner = photo_area(rect, 0.0, "polaroid")
    top = inner.y + inner.h
    return Rect(inner.x, top, inner.w, max(0.0, rect.y + rect.h - top))


CAPTION_EM = 0.6  # font size relative to the caption strip height
CAPTION_INK = "#2d3040"


def cell_dpi(pw: int, ph: int, rect: Rect, border: float = 0.0, zoom: float = 1.0, frame: str = "plain") -> float:
    inner = photo_area(rect, border, frame)
    if inner.w <= 0 or inner.h <= 0:
        return float("inf")
    vw, _ = visible_pixels(pw, ph, inner.aspect)
    return effective_dpi(vw / max(zoom, 1e-6), inner.w)


def zone_overlap(rect: Rect, zones: list[Zone], samples: int = 10) -> float:
    """Approximate fraction of a rectangle covered by keep-out zones."""
    if not zones or rect.w <= 0 or rect.h <= 0:
        return 0.0
    total = 0.0
    sampled: list[Zone] = []
    for z in zones:
        ix0, iy0 = max(rect.x, z.x), max(rect.y, z.y)
        ix1, iy1 = min(rect.x + rect.w, z.x + z.w), min(rect.y + rect.h, z.y + z.h)
        if ix1 <= ix0 or iy1 <= iy0:
            continue
        if z.kind == "rect":
            total += (ix1 - ix0) * (iy1 - iy0)
        else:
            sampled.append(z)
    if sampled:
        # sample only where no rectangular zone already counts (approximation)
        hit = 0
        for i in range(samples):
            px = rect.x + (i + 0.5) / samples * rect.w
            for j in range(samples):
                py = rect.y + (j + 0.5) / samples * rect.h
                if any(z.contains(px, py) for z in sampled):
                    hit += 1
        total += hit / (samples * samples) * rect.area
    return min(1.0, total / rect.area)


def _res_penalty(dpi: float, th: Thresholds) -> float:
    if dpi >= th.green:
        return 0.0
    if dpi >= th.yellow:
        return 0.5 * (th.green - dpi) / th.green
    return 1.0 + (th.yellow - dpi) / th.yellow


def score_layout(layout: Layout, req: LayoutRequest) -> float:
    """Lower is better."""
    cells = layout.cells
    if not cells:
        return float("inf")
    crops, res, zones, areas, cuts = [], [], [], [], []
    for c in cells:
        crops.append(crop_loss(req.aspects[c.photo], c.rect.aspect))
        if req.faces:
            cuts.append(req.face_cut(c.photo, photo_area(c.rect, req.border, layout.frame).aspect))
        pw, ph = req.pixel_sizes[c.photo]
        res.append(_res_penalty(cell_dpi(pw, ph, c.rect, req.border, frame=layout.frame), req.thresholds))
        zones.append(zone_overlap(c.rect, req.zones))
        areas.append(c.rect.area)
    n = len(cells)
    mean_area = sum(areas) / n
    balance = max(0.0, 0.3 - min(areas) / mean_area) if n > 1 else 0.0
    focus_pen = 0.0
    if req.focus:
        largest = max(cells, key=lambda c: c.rect.area).rect.area
        for c in cells:
            if c.photo in req.focus and c.rect.area < largest * 0.98:
                focus_pen += 1.0
    return layout.penalty + (
        3.0 * (sum(crops) / n + 0.5 * max(crops))
        + 2.0 * (sum(res) / n + 0.5 * max(res))
        + 2.0 * (sum(zones) / n + 0.5 * max(zones))
        + 2.0 * balance
        + 2.0 * focus_pen
        + (4.0 * (sum(cuts) / n + 0.5 * max(cuts)) if cuts else 0.0)
    )


# ---------------------------------------------------------------- assignment


def assign(photos: list[int], rects: list[Rect], req: LayoutRequest) -> list[Cell]:
    """Assign photos to given rectangles, minimising crop and resolution penalties."""
    largest = max(range(len(rects)), key=lambda i: rects[i].area) if rects else 0

    def cost(p: int, r: int) -> float:
        rect = rects[r]
        pw, ph = req.pixel_sizes[p]
        c = 3.0 * crop_loss(req.aspects[p], rect.aspect)
        c += 2.0 * _res_penalty(cell_dpi(pw, ph, rect, req.border), req.thresholds)
        c += 4.0 * req.face_cut(p, rect.aspect)
        if p in req.focus and r != largest:
            c += 2.0 * (1.0 - rect.area / rects[largest].area)
        return c

    if req.keep_order:
        order = sorted(range(len(rects)), key=lambda i: (round(rects[i].y, 1), rects[i].x))
        return [Cell(rects[r], p) for p, r in zip(photos, order)]

    m = len(photos)
    matrix = [[cost(p, r) for r in range(m)] for p in photos]
    # greedy start
    pairs = sorted(((matrix[i][j], i, j) for i in range(m) for j in range(m)))
    used_p, used_r, mapping = set(), set(), [0] * m
    for _, i, j in pairs:
        if i not in used_p and j not in used_r:
            used_p.add(i)
            used_r.add(j)
            mapping[i] = j
    # pairwise swap improvement
    improved = True
    while improved:
        improved = False
        for a in range(m):
            for b in range(a + 1, m):
                ra, rb = mapping[a], mapping[b]
                if matrix[a][rb] + matrix[b][ra] < matrix[a][ra] + matrix[b][rb] - 1e-9:
                    mapping[a], mapping[b] = rb, ra
                    improved = True
    return [Cell(rects[mapping[i]], photos[i]) for i in range(m)]


# ---------------------------------------------------------------- grid


def _row_patterns(n: int, rows: int, limit: int = 12) -> list[list[int]]:
    base, extra = divmod(n, rows)
    if base == 0:
        return []
    if extra == 0:
        return [[base] * rows]
    patterns = []
    for combo in itertools.combinations(range(rows), extra):
        patterns.append([base + (1 if i in combo else 0) for i in range(rows)])
        if len(patterns) >= limit:
            break
    return patterns


def grid_rects(counts: list[int], area: Rect, gap: float, vertical: bool = False) -> list[Rect]:
    a = area.transposed() if vertical else area
    rows = len(counts)
    row_h = (a.h - gap * (rows - 1)) / rows
    rects = []
    y = a.y
    for cnt in counts:
        cw = (a.w - gap * (cnt - 1)) / cnt
        x = a.x
        for _ in range(cnt):
            rects.append(Rect(x, y, cw, row_h))
            x += cw + gap
        y += row_h + gap
    return [r.transposed() for r in rects] if vertical else rects


def grid_candidates(req: LayoutRequest, photos: list[int], area: Rect) -> list[Layout]:
    n = len(photos)
    out = []
    if req.columns:
        cols = max(1, min(req.columns, n))
        rows = math.ceil(n / cols)
        counts = [cols] * (rows - 1) + [n - cols * (rows - 1)]
        rects = grid_rects(counts, area, req.gap)
        out.append(Layout("grid", assign(photos, rects, req), label=f"Raster {cols} Spalten"))
        return out
    for vertical in (False, True):
        a = area.transposed() if vertical else area
        r0 = math.sqrt(n * a.h / max(a.w, 1e-6))
        rows_range = range(max(1, math.floor(r0) - 1), min(n, math.ceil(r0) + 1) + 1)
        for rows in rows_range:
            for counts in _row_patterns(n, rows):
                rects = grid_rects(counts, area, req.gap, vertical)
                if any(r.w <= 0 or r.h <= 0 for r in rects):
                    continue
                out.append(Layout("grid", assign(photos, rects, req), label="Raster"))
    return out


# ---------------------------------------------------------------- justified mosaic


def _partition(aspects: list[float], width: float, height: float, gap: float, k: int) -> list[int] | None:
    """Split an ordered sequence into k rows of similar height; returns row lengths."""
    n = len(aspects)
    if k > n:
        return None
    target = (height - gap * (k - 1)) / k
    if target <= 0:
        return None
    prefix = [0.0]
    for a in aspects:
        prefix.append(prefix[-1] + a)
    INF = float("inf")

    def row_cost(i: int, j: int) -> float:  # items i..j-1
        m = j - i
        usable = width - gap * (m - 1)
        if usable <= 0:
            return INF
        h = usable / (prefix[j] - prefix[i])
        return math.log(h / target) ** 2

    best = [[INF] * (n + 1) for _ in range(k + 1)]
    back = [[0] * (n + 1) for _ in range(k + 1)]
    best[0][0] = 0.0
    for r in range(1, k + 1):
        for j in range(r, n + 1):
            for i in range(r - 1, j):
                if best[r - 1][i] == INF:
                    continue
                c = best[r - 1][i] + row_cost(i, j)
                if c < best[r][j]:
                    best[r][j] = c
                    back[r][j] = i
    if best[k][n] == INF:
        return None
    lengths, j = [], n
    for r in range(k, 0, -1):
        i = back[r][j]
        lengths.append(j - i)
        j = i
    return lengths[::-1]


def justified_rects(aspects: list[float], area: Rect, gap: float, k: int, vertical: bool = False) -> list[Rect] | None:
    a = area.transposed() if vertical else area
    asp = [1.0 / x for x in aspects] if vertical else list(aspects)
    lengths = _partition(asp, a.w, a.h, gap, k)
    if lengths is None:
        return None
    rows, idx = [], 0
    for m in lengths:
        items = asp[idx : idx + m]
        h = (a.w - gap * (m - 1)) / sum(items)
        rows.append((items, h))
        idx += m
    total_h = sum(h for _, h in rows)
    s = (a.h - gap * (k - 1)) / total_h
    rects = []
    y = a.y
    for items, h in rows:
        x = a.x
        usable = a.w - gap * (len(items) - 1)
        hs = h * s
        for it in items:
            w = usable * it / sum(items)
            rects.append(Rect(x, y, w, hs))
            x += w + gap
        y += hs + gap
    return [r.transposed() for r in rects] if vertical else rects


def _orders(photos: list[int], req: LayoutRequest, rng: random.Random, shuffles: int) -> list[list[int]]:
    orders = [list(photos)]
    if req.keep_order or len(photos) < 2:
        return orders
    orders.append(sorted(photos, key=lambda p: req.aspects[p]))
    orders.append(sorted(photos, key=lambda p: -req.aspects[p]))
    seen = {tuple(o) for o in orders}
    attempts = 0
    while len(orders) < shuffles + 3 and attempts < shuffles * 4:
        attempts += 1
        o = list(photos)
        rng.shuffle(o)
        if tuple(o) not in seen:
            seen.add(tuple(o))
            orders.append(o)
    return orders


def _row_range(asp: list[float], area: Rect, vertical: bool, spread: int = 2) -> range:
    """Plausible row counts for a justified layout (around the ideal value)."""
    n = len(asp)
    a = area.transposed() if vertical else area
    mean = sum((1.0 / x) if vertical else x for x in asp) / n
    k0 = round(math.sqrt(max(n * mean * a.h / max(a.w, 1e-6), 1e-6)))
    return range(max(1, k0 - spread), min(n, k0 + spread) + 1)


def mosaic_candidates(
    req: LayoutRequest, photos: list[int], area: Rect, rng: random.Random, shuffles: int = 16, kind: str = "mosaic"
) -> list[Layout]:
    n = len(photos)
    out = []
    for vertical in (False, True):
        for order in _orders(photos, req, rng, shuffles):
            asp = [req.aspects[p] for p in order]
            for k in _row_range(asp, area, vertical):
                rects = justified_rects(asp, area, req.gap, k, vertical)
                if rects is None:
                    continue
                out.append(Layout(kind, [Cell(r, p) for r, p in zip(rects, order)], label="Mosaik"))
    return out


# ---------------------------------------------------------------- hero


def _split(area: Rect, side: str, size: float, gap: float) -> tuple[Rect, Rect]:
    if side == "left":
        return Rect(area.x, area.y, size, area.h), Rect(area.x + size + gap, area.y, area.w - size - gap, area.h)
    if side == "right":
        return Rect(area.x + area.w - size, area.y, size, area.h), Rect(area.x, area.y, area.w - size - gap, area.h)
    if side == "top":
        return Rect(area.x, area.y, area.w, size), Rect(area.x, area.y + size + gap, area.w, area.h - size - gap)
    return Rect(area.x, area.y + area.h - size, area.w, size), Rect(area.x, area.y, area.w, area.h - size - gap)


def hero_candidates(req: LayoutRequest, photos: list[int], area: Rect, rng: random.Random) -> list[Layout]:
    n = len(photos)
    if n < 2:
        return []
    focus = [p for p in photos if p in req.focus]
    if focus:
        heroes = focus[:1]
    else:
        heroes = sorted(photos, key=lambda p: -(req.pixel_sizes[p][0] * req.pixel_sizes[p][1]))[:3]
    out = []
    for hero in heroes:
        rest = [p for p in photos if p != hero]
        a = req.aspects[hero]
        for side in ("left", "right", "top", "bottom"):
            horizontal = side in ("left", "right")
            full = area.w if horizontal else area.h
            exact = area.h * a if horizontal else area.w / a
            sizes = {round(full * f, 3) for f in (0.5, 0.6, 0.67)}
            if 0.4 * full <= exact <= 0.8 * full:
                sizes.add(round(exact, 3))
            for size in sorted(sizes):
                hero_rect, rest_rect = _split(area, side, size, req.gap)
                if rest_rect.w <= 0 or rest_rect.h <= 0:
                    continue
                for sub in mosaic_candidates(req, rest, rest_rect, rng, shuffles=3):
                    cells = [Cell(hero_rect, hero)] + sub.cells
                    out.append(Layout("hero", cells, label="Hauptbild"))
    return out


# ---------------------------------------------------------------- strip


def strip_candidates(req: LayoutRequest, photos: list[int], area: Rect) -> list[Layout]:
    """Photos side by side in one row (or stacked in one column), optionally two rows."""
    n = len(photos)
    out = []
    for vertical, label in ((False, "Nebeneinander"), (True, "Untereinander")):
        rects = grid_rects([n], area, req.gap, vertical)
        if all(r.w > 0 and r.h > 0 for r in rects):
            out.append(Layout("strip", assign(photos, rects, req), label=label))
    if n >= 4:
        counts = [math.ceil(n / 2), n // 2]
        for vertical, label in ((True, "Zwei Reihen nebeneinander"), (False, "Zwei Reihen untereinander")):
            rects = grid_rects(counts, area, req.gap, vertical)
            out.append(Layout("strip", assign(photos, rects, req), label=label))
    return out


# ---------------------------------------------------------------- free placement (scatter, polaroid)


def free_area(area: Rect, zones: list[Zone], margin: float = 2.0) -> Rect:
    """Area below keep-out zones at the top edge (spiral binding, hanging hole)."""
    top = area.y
    for z in zones:
        if z.y <= area.y + 1.0 and z.x < area.x + area.w and z.x + z.w > area.x:
            top = max(top, z.y + z.h + margin)
    if top - area.y > 0.25 * area.h:
        top = area.y
    return Rect(area.x, top, area.w, area.h - (top - area.y))


def rotated_half_extents(w: float, h: float, angle: float) -> tuple[float, float]:
    a = math.radians(angle)
    c, s = abs(math.cos(a)), abs(math.sin(a))
    return (w * c + h * s) / 2, (w * s + h * c) / 2


def _local_points(cell: Cell, k: int = 7) -> np.ndarray:
    """k×k sample points of a (rotated) cell in world coordinates."""
    r = cell.rect
    u = (np.arange(k) + 0.5) / k - 0.5
    lx, ly = np.meshgrid(u * r.w, u * r.h)
    a = math.radians(cell.angle)
    x = lx * math.cos(a) - ly * math.sin(a) + r.x + r.w / 2
    y = lx * math.sin(a) + ly * math.cos(a) + r.y + r.h / 2
    return np.column_stack((x.ravel(), y.ravel()))


def _inside(points: np.ndarray, cell: Cell) -> np.ndarray:
    r = cell.rect
    a = -math.radians(cell.angle)
    dx = points[:, 0] - (r.x + r.w / 2)
    dy = points[:, 1] - (r.y + r.h / 2)
    lx = dx * math.cos(a) - dy * math.sin(a)
    ly = dx * math.sin(a) + dy * math.cos(a)
    return (np.abs(lx) <= r.w / 2) & (np.abs(ly) <= r.h / 2)


def score_free(layout: Layout, req: LayoutRequest) -> float:
    """Score for overlapping layouts: hidden parts, empty page, resolution, zones."""
    cells = layout.cells
    if not cells:
        return float("inf")
    hidden = []
    for i, c in enumerate(cells):
        pts = _local_points(c)
        covered = np.zeros(len(pts), dtype=bool)
        for d in cells[i + 1 :]:
            covered |= _inside(pts, d)
        hidden.append(float(covered.mean()))
    a = req.area
    gx, gy = np.meshgrid(a.x + (np.arange(24) + 0.5) / 24 * a.w, a.y + (np.arange(24) + 0.5) / 24 * a.h)
    grid = np.column_stack((gx.ravel(), gy.ravel()))
    any_cell = np.zeros(len(grid), dtype=bool)
    for c in cells:
        any_cell |= _inside(grid, c)
    coverage = float(any_cell.mean())
    res = []
    for c in cells:
        pw, ph = req.pixel_sizes[c.photo]
        res.append(_res_penalty(cell_dpi(pw, ph, c.rect, req.border, frame=layout.frame), req.thresholds))
    zone_hits = []
    for c in cells:
        pts = _local_points(c, 5)
        zone_hits.append(float(np.mean([any(z.contains(x, y) for z in req.zones) for x, y in pts])) if req.zones else 0.0)
    n = len(cells)
    over = [max(0.0, h - 0.18) for h in hidden]
    return layout.penalty + (
        4.0 * (sum(over) / n + 0.7 * max(over))
        + 1.5 * max(0.0, 0.9 - coverage)
        + 2.0 * (sum(res) / n + 0.5 * max(res))
        + 2.0 * (sum(zone_hits) / n)
        + 4.0 * (sum(cuts) / n if (cuts := [req.face_cut(c.photo, photo_area(c.rect, req.border, layout.frame).aspect)
                                             for c in cells]) else 0.0)
    )


def _row_counts(n: int, rows: int) -> list[int]:
    base, extra = divmod(n, rows)
    return [base + (1 if i < extra else 0) for i in range(rows)]


def free_candidates(
    req: LayoutRequest, photos: list[int], area: Rect, rng: random.Random, polaroid: bool, attempts: int = 12
) -> list[Layout]:
    region = free_area(area, req.zones).inset(3.0)  # room for the shadow
    n = len(photos)
    kind = "polaroid" if polaroid else "scatter"
    out = []
    variants = [("gestreut", False), ("geordnet", True)] if polaroid else [("", False)]
    for name, tidy in variants:
        mean_aspect = POLAROID_ASPECT if polaroid else sum(req.aspects[p] for p in photos) / n
        r0 = math.sqrt(n * region.h * mean_aspect / max(region.w, 1e-6))
        row_options = sorted({max(1, min(n, round(r0))), max(1, min(n, math.floor(r0))), max(1, min(n, math.ceil(r0)))})
        for attempt in range(attempts):
            rows = row_options[attempt % len(row_options)]
            counts = _row_counts(n, rows)
            order = list(photos)
            if not req.keep_order:
                rng.shuffle(order)
            ch = region.h / rows
            cells: list[Cell] = []
            it = iter(order)
            for ri, cnt in enumerate(counts):
                cw = region.w / cnt
                for ci in range(cnt):
                    p = next(it)
                    asp = POLAROID_ASPECT if polaroid else req.aspects[p]
                    f = rng.uniform(0.84, 0.9) if tidy else rng.uniform(1.08, 1.28)
                    bw, bh = cw * f, ch * f
                    w, h = (bw, bw / asp) if bw / asp <= bh else (bh * asp, bh)
                    jitter = 0.03 if tidy else 0.16
                    cx = region.x + (ci + 0.5) * cw + rng.uniform(-jitter, jitter) * cw
                    cy = region.y + (ri + 0.5) * ch + rng.uniform(-jitter, jitter) * ch
                    max_a = min(3.0, req.max_angle) if tidy else req.max_angle
                    angle = rng.uniform(-max_a, max_a)
                    hx, hy = rotated_half_extents(w, h, angle)
                    if 2 * hx > region.w or 2 * hy > region.h:  # too big: shrink to fit
                        k = min(region.w / (2 * hx), region.h / (2 * hy))
                        w, h, hx, hy = w * k, h * k, hx * k, hy * k
                    cx = min(max(cx, region.x + hx), region.x + region.w - hx)
                    cy = min(max(cy, region.y + hy), region.y + region.h - hy)
                    cells.append(Cell(Rect(cx - w / 2, cy - h / 2, w, h), p, angle))
            if not tidy:
                rng.shuffle(cells)  # random stacking order
            label = KIND_LABELS[kind] + (f" {name}" if name else "")
            out.append(Layout(kind, cells, label=label, frame="polaroid" if polaroid else "plain"))
    return out


# ---------------------------------------------------------------- shape collage


def _contain(region: Rect, aspect: float, inset: float = 0.0) -> Rect:
    r = region.inset(inset)
    if r.w / r.h > aspect:
        w, h = r.h * aspect, r.h
    else:
        w, h = r.w, r.w / aspect
    return Rect(r.x + (r.w - w) / 2, r.y + (r.h - h) / 2, w, h)


def _allocate(n: int, weights: list[float]) -> list[int]:
    """At least one photo per span; the rest so that cells get similar areas."""
    counts = [1] * len(weights)
    for _ in range(n - len(weights)):
        i = max(range(len(weights)), key=lambda j: weights[j] / (counts[j] + 1))
        counts[i] += 1
    return counts


def shape_candidates(req: LayoutRequest, photos: list[int], area: Rect) -> list[Layout]:
    """Rows of photos clipped to a shape: each row band is split at the shape's
    outline into spans, and each span gets photos according to its size."""
    spec = req.shape or ShapeSpec()
    region = free_area(area, req.zones)
    box = _contain(region, shape_aspect(spec), inset=2.0)
    ppm = 2.0
    mw, mh = max(1, math.ceil(box.w * ppm)), max(1, math.ceil(box.h * ppm))
    mask = rasterize(rings_in_box(spec, box), (mw, mh), origin=(box.x, box.y), scale=ppm) > 0.5
    n = len(photos)
    fill = float(mask.mean()) or 1.0
    mean_aspect = sum(req.aspects[p] for p in photos) / n
    cell_area = fill * box.w * box.h / n
    k0 = max(1, round(box.h / math.sqrt(cell_area / mean_aspect)))
    min_span = max(3 * req.gap, 0.04 * box.w, 4.0)
    out = []
    for k in range(max(1, k0 - 2), k0 + 3):
        band_h = (box.h - req.gap * (k - 1)) / k
        if band_h < 4.0:
            continue
        spans = []  # (y, x0, x1)
        for b in range(k):
            y = box.y + b * (band_h + req.gap)
            r0 = int((y - box.y) * ppm)
            r1 = max(r0 + 1, int((y + band_h - box.y) * ppm))
            cov = mask[r0:r1].mean(axis=0)
            on = np.concatenate(([False], cov > 0.3, [False]))
            edges = np.flatnonzero(on[1:] != on[:-1])
            for c0, c1 in zip(edges[::2], edges[1::2]):
                x0, x1 = box.x + c0 / ppm, box.x + c1 / ppm
                if x1 - x0 >= min_span:
                    spans.append((y, x0, x1))
        if not spans or len(spans) > n:
            continue
        counts = _allocate(n, [(x1 - x0) for _, x0, x1 in spans])
        rects: list[Rect] = []
        ok = True
        for (y, x0, x1), m in zip(spans, counts):
            w = (x1 - x0 - req.gap * (m - 1)) / m
            if w < 3.0:
                ok = False
                break
            rects.extend(Rect(x0 + i * (w + req.gap), y, w, band_h) for i in range(m))
        if not ok:
            continue
        cells = assign(photos, rects, req)
        # cells mostly outside the outline show little of their photo
        vis = []
        for c in cells:
            r = c.rect
            sub = mask[
                int((r.y - box.y) * ppm) : max(int((r.y - box.y) * ppm) + 1, int((r.y + r.h - box.y) * ppm)),
                int((r.x - box.x) * ppm) : max(int((r.x - box.x) * ppm) + 1, int((r.x + r.w - box.x) * ppm)),
            ]
            vis.append(float(sub.mean()) if sub.size else 0.0)
        penalty = float(4.0 * sum(max(0.0, 0.6 - v) for v in vis) / n)
        out.append(Layout("shape", cells, label=spec.label, shape=spec, shape_box=box, penalty=penalty))
    return out


# ---------------------------------------------------------------- engine


# ---------------------------------------------------------------- locked cells


def _slab_regions(a: Rect, obstacles: list[Rect]) -> list[Rect]:
    """Free rectangles of ``a`` around ``obstacles``: horizontal slabs between all
    obstacle edges, merged downwards where the free interval stays the same."""
    eps = 1e-6
    ys = sorted({a.y, a.y + a.h} | {min(max(v, a.y), a.y + a.h) for o in obstacles for v in (o.y, o.y + o.h)})
    out: list[Rect] = []
    open_: dict[tuple[float, float], tuple[float, float]] = {}
    for y0, y1 in zip(ys, ys[1:]):
        if y1 - y0 < eps:
            continue
        blocked = sorted(
            (max(o.x, a.x), min(o.x + o.w, a.x + a.w)) for o in obstacles if o.y < y1 - eps and o.y + o.h > y0 + eps
        )
        x, free = a.x, []
        for b0, b1 in blocked:
            if b0 > x + eps:
                free.append((x, b0))
            x = max(x, b1)
        if a.x + a.w > x + eps:
            free.append((x, a.x + a.w))
        new_open = {}
        for x0, x1 in free:
            key = (round(x0, 6), round(x1, 6))
            prev = open_.get(key)
            new_open[key] = (prev[0], y1) if prev is not None and abs(prev[1] - y0) < eps else (y0, y1)
        for key, (s, e) in open_.items():
            if key not in new_open or new_open[key][0] != s:
                out.append(Rect(key[0], s, key[1] - key[0], e - s))
        open_ = new_open
    out += [Rect(k[0], s, k[1] - k[0], e - s) for k, (s, e) in open_.items()]
    return out


def _separate(rects: list[Rect], gap: float) -> list[Rect]:
    """Shrink touching rectangles so that neighbours keep ``gap`` between them."""
    eps = 1e-6
    out = []
    for r in rects:
        left = top = right = bottom = 0.0
        for q in rects:
            if q is r:
                continue
            v_overlap = min(r.y + r.h, q.y + q.h) - max(r.y, q.y) > eps
            h_overlap = min(r.x + r.w, q.x + q.w) - max(r.x, q.x) > eps
            if v_overlap and abs(r.x + r.w - q.x) < eps:
                right = gap / 2
            if v_overlap and abs(q.x + q.w - r.x) < eps:
                left = gap / 2
            if h_overlap and abs(r.y + r.h - q.y) < eps:
                bottom = gap / 2
            if h_overlap and abs(q.y + q.h - r.y) < eps:
                top = gap / 2
        out.append(Rect(r.x + left, r.y + top, max(0.0, r.w - left - right), max(0.0, r.h - top - bottom)))
    return out


def free_regions(area: Rect, obstacles: list[Rect], gap: float, min_size: float = 15.0) -> list[Rect]:
    """The space left free by locked cells as a few rectangles (best of a
    horizontal and a vertical split: most usable area, then fewest pieces)."""
    best: tuple | None = None
    for transpose in (False, True):
        a = area.transposed() if transpose else area
        obs = [o.transposed() if transpose else o for o in obstacles]
        rects = _slab_regions(a, obs)
        if transpose:
            rects = [r.transposed() for r in rects]
        rects = [r for r in _separate(rects, gap) if r.w >= min_size and r.h >= min_size]
        usable = sum(r.area for r in rects) / max(area.area, 1e-6)
        key = (-round(usable, 2), len(rects))
        if best is None or key < best[0]:
            best = (key, rects)
    rects = best[1] if best else []
    return sorted(rects, key=lambda r: (round(r.y, 1), r.x))


def _subrequest(req: LayoutRequest, photos: list[int], area: Rect) -> LayoutRequest:
    return LayoutRequest(
        aspects=[req.aspects[p] for p in photos],
        pixel_sizes=[req.pixel_sizes[p] for p in photos],
        area=area,
        gap=req.gap,
        border=req.border,
        zones=req.zones,
        focus={i for i, p in enumerate(photos) if p in req.focus},
        thresholds=req.thresholds,
        keep_order=req.keep_order,
        columns=None,
        shape=req.shape,
        max_angle=req.max_angle,
        faces=[req.faces[p] for p in photos] if req.faces else None,
    )


def _fixed_cells(req: LayoutRequest) -> list[Cell]:
    return [Cell(rect, p, angle) for p, rect, angle in req.fixed]


def fixed_candidates(req: LayoutRequest, kind: str, rng: random.Random, attempts: int = 5) -> list[Layout]:
    """Layouts that keep the locked cells and arrange the other photos around them."""
    fixed = _fixed_cells(req)
    locked = {c.photo for c in fixed}
    free = [p for p in range(req.n) if p not in locked]
    note = f" · {len(fixed)} gesperrt"
    if not free:
        return [Layout(kind if kind != "auto" else "grid", fixed, label="gesperrt")]
    if kind in FREE_KINDS:
        sub = _subrequest(req, free, req.area)
        out = []
        for lay in free_candidates(sub, list(range(len(free))), req.area, rng, polaroid=kind == "polaroid"):
            cells = [Cell(c.rect, free[c.photo], c.angle) for c in lay.cells] + fixed
            out.append(Layout(lay.kind, cells, label=lay.label + note, frame=lay.frame))
        return out
    obstacles = []
    for c in fixed:
        hx, hy = rotated_half_extents(c.rect.w, c.rect.h, c.angle)
        cx, cy = c.rect.x + c.rect.w / 2, c.rect.y + c.rect.h / 2
        obstacles.append(Rect(cx - hx - req.gap, cy - hy - req.gap, 2 * hx + 2 * req.gap, 2 * hy + 2 * req.gap))
    regions = free_regions(req.area, obstacles, req.gap, min_size=max(15.0, 3 * req.gap))
    if not regions:
        return []
    total = sum(r.area for r in regions)
    regions = [r for r in regions if r.area >= 0.3 * total / len(free)] or [max(regions, key=lambda r: r.area)]
    if len(free) < len(regions):
        regions = sorted(sorted(regions, key=lambda r: -r.area)[: len(free)], key=lambda r: (round(r.y, 1), r.x))
    counts = _allocate(len(free), [r.area for r in regions])
    sub_kind = kind if kind in ("auto", "grid", "mosaic", "hero", "strip") else "auto"
    out: list[Layout] = []
    for attempt in range(attempts):
        if req.keep_order:
            order = list(free)
            if attempt:
                break
        elif attempt == 0:
            # wide photos to wide regions
            order = sorted(free, key=lambda p: -req.aspects[p])
            ranked = sorted(range(len(regions)), key=lambda i: -regions[i].aspect)
            chunks_by_region: dict[int, list[int]] = {}
            k = 0
            for i in ranked:
                chunks_by_region[i] = order[k : k + counts[i]]
                k += counts[i]
        else:
            order = list(free)
            rng.shuffle(order)
        if req.keep_order or attempt > 0:
            chunks_by_region, k = {}, 0
            for i in range(len(regions)):
                chunks_by_region[i] = order[k : k + counts[i]]
                k += counts[i]
        per_region = []
        for i, region in enumerate(regions):
            chunk = chunks_by_region[i]
            if not chunk:
                continue
            lays = suggest(_subrequest(req, chunk, region), sub_kind if len(chunk) > 1 else "grid", 0, 2)
            if not lays:
                break
            per_region.append((chunk, lays))
        else:
            for v in range(2):
                cells, labels = [], []
                for chunk, lays in per_region:
                    lay = lays[min(v, len(lays) - 1)]
                    cells += [Cell(c.rect, chunk[c.photo], c.angle) for c in lay.cells]
                    labels.append(lay.label)
                main = max(per_region, key=lambda cl: len(cl[0]))[1][0]
                out.append(Layout(kind if kind != "auto" else main.kind, cells + fixed, label=main.label + note))
    return out


def single_layout(req: LayoutRequest, photos: list[int], area: Rect) -> list[Layout]:
    return [Layout("grid", [Cell(area, photos[0])], label="Einzelbild")]


def suggest(req: LayoutRequest, kind: str = "auto", seed: int = 0, count: int = 6) -> list[Layout]:
    """Return up to ``count`` distinct layouts, best first.

    ``seed`` makes "Neu würfeln" reproducible: the same seed always yields the same
    suggestions; seed 0 returns the plain best-scored results.
    """
    rng = random.Random(seed)
    photos = list(range(req.n))
    if not photos:
        return []
    area = req.area
    cands: list[Layout] = []
    if req.fixed and kind != "shape":
        cands = fixed_candidates(req, kind, rng)
        if not cands:  # locked cells leave no room: arrange everything anew
            req = replace(req, fixed=[], _cut_memo={})
    if cands:
        pass
    elif kind == "scatter":
        cands = free_candidates(req, photos, area, rng, polaroid=False)
    elif kind == "polaroid":
        cands = free_candidates(req, photos, area, rng, polaroid=True)
    elif kind == "shape":
        cands = shape_candidates(req, photos, area)
    elif len(photos) == 1:
        cands = single_layout(req, photos, area)
    else:
        if kind in ("auto", "grid"):
            cands += grid_candidates(req, photos, area)
        if kind in ("auto", "mosaic"):
            cands += mosaic_candidates(req, photos, area, rng)
        if kind in ("auto", "hero"):
            cands += hero_candidates(req, photos, area, rng)
        if kind == "strip":
            cands += strip_candidates(req, photos, area)
    for c in cands:
        c.score = score_free(c, req) if c.kind in FREE_KINDS else score_layout(c, req)
    if seed:
        jitter = random.Random(seed * 7919 + 1)
        keyed = [(c.score * (1.0 + jitter.uniform(0.0, 0.35)), i) for i, c in enumerate(cands)]
    else:
        keyed = [(c.score, i) for i, c in enumerate(cands)]
    keyed.sort()
    ordered = [cands[i] for _, i in keyed]
    result: list[Layout] = []
    seen: set = set()

    def take(c: Layout) -> None:
        sig = c.signature()
        if sig not in seen:
            seen.add(sig)
            result.append(c)

    # best of every kind/variant first, so the suggestions differ visibly
    best_per_label: dict[str, Layout] = {}
    for c in ordered:
        best_per_label.setdefault(c.label if kind != "auto" else c.kind, c)
    for c in sorted(best_per_label.values(), key=lambda c: ordered.index(c)):
        take(c)
    for c in ordered:
        if len(result) >= count:
            break
        take(c)
    return result[:count]
