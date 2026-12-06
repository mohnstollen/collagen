"""Automatic pre-selection (stage 2) and replacement candidates.

Stage 1 (analysis.assess) rates every photo and groups series/duplicates.
Stage 2 picks N photos for a collage: the best of each series, without blurry
or badly exposed shots, spread over the capture time so that a whole trip
shows up and not just the afternoon with the most pictures.
"""

from __future__ import annotations

from pathlib import Path

from .analysis import Quality, hamming
from .photos import PhotoInfo

#: above this many photos a collage gets crowded (photos of a few cm)
MANY_PHOTOS = 24


def _when(info: PhotoInfo | None) -> float:
    if info is None:
        return 0.0
    if info.taken is not None:
        return info.taken.timestamp()
    return info.mtime


def _score(q: Quality | None) -> float:
    return q.score if q is not None else 50.0


def _flagged(q: Quality | None) -> bool:
    return q is not None and (q.blurry or q.dark or q.bright)


def suggested_count(width_mm: float, height_mm: float) -> int:
    """A sensible number of photos for a page: about 8.5 × 8.5 cm per photo, 6–20."""
    n = round(width_mm * height_mm / (85 * 85))
    return max(6, min(20, n))


def average_size_cm(width_mm: float, height_mm: float, n: int) -> float:
    """Side of a square photo if ``n`` photos shared the page (gaps ignored)."""
    if n <= 0:
        return 0.0
    return (width_mm * height_mm / n) ** 0.5 / 10


def auto_select(
    paths: list[Path],
    infos: dict[Path, PhotoInfo],
    ratings: dict[Path, Quality],
    n: int,
    best_of_series: bool = True,
    skip_flagged: bool = True,
    spread: bool = True,
    keep: set[Path] | None = None,
) -> list[Path]:
    """Choose ``n`` photos of ``paths``; the result keeps the order of ``paths``.

    ``keep`` (e.g. main pictures) are always part of the selection.
    Without ratings (analysis still running) every photo counts as average.
    """
    keep = {p for p in (keep or set()) if p in paths}
    n = max(n, len(keep))
    if n >= len(paths):
        return list(paths)
    first, reserve = [], []
    for p in paths:
        q = ratings.get(p)
        if p in keep:
            continue
        if (best_of_series and q is not None and q.group is not None and not q.best_in_group) or (
            skip_flagged and _flagged(q)
        ):
            reserve.append(p)
        else:
            first.append(p)
    need = n - len(keep)
    chosen: list[Path]
    if len(first) <= need:
        # fill up from the reserve: unflagged series members before flagged photos
        reserve.sort(key=lambda p: (_flagged(ratings.get(p)), -_score(ratings.get(p))))
        chosen = first + reserve[: need - len(first)]
    elif spread:
        # equal-count time slices: busy days get more photos, but every part of
        # the timeline is represented; the best photo of each slice wins
        by_time = sorted(first, key=lambda p: (_when(infos.get(p)), str(p)))
        chosen = []
        for k in range(need):
            a = k * len(by_time) // need
            b = (k + 1) * len(by_time) // need
            chosen.append(max(by_time[a:b], key=lambda p: _score(ratings.get(p))))
    else:
        chosen = sorted(first, key=lambda p: -_score(ratings.get(p)))[:need]
    picked = set(chosen) | keep
    return [p for p in paths if p in picked]


def similar_photos(
    path: Path,
    candidates: list[Path],
    infos: dict[Path, PhotoInfo],
    ratings: dict[Path, Quality],
    limit: int = 6,
    window_s: float = 3 * 3600,
) -> list[Path]:
    """Replacement candidates for ``path``: other shots of the same series first
    (best first), then photos that look alike or were taken around the same time."""
    q0 = ratings.get(path)
    t0 = _when(infos.get(path))
    has_time = infos.get(path) is not None and infos[path].taken is not None
    scored = []
    for p in candidates:
        if p == path:
            continue
        q = ratings.get(p)
        same = q0 is not None and q is not None and q0.group is not None and q.group == q0.group
        dist = 1.0
        if q0 is not None and q is not None:
            dist = hamming(q0.metrics.phash, q.metrics.phash) / 64
        if has_time and infos.get(p) is not None and infos[p].taken is not None:
            dt = abs(_when(infos[p]) - t0)
            near = max(0.0, 1 - dt / window_s)
        else:
            near = 0.0
        if not same and near == 0 and dist > 0.35:
            continue  # neither similar nor from the same moment
        rank = (0 if same else 1, -(near * 0.6 + (1 - dist) * 0.4) - _score(q) / 1000)
        scored.append((rank, str(p), p))
    scored.sort()
    return [p for _r, _s, p in scored[:limit]]


__all__ = [
    "MANY_PHOTOS",
    "auto_select",
    "average_size_cm",
    "similar_photos",
    "suggested_count",
]
