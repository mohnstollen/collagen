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
    return q is not None and (q.blurry or q.dark or q.bright or q.junk)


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


def diverse_order(
    paths: list[Path],
    infos: dict[Path, PhotoInfo],
    ratings: dict[Path, Quality],
    embeddings: dict | None = None,
    limit: int | None = None,
) -> list[Path]:
    """All of ``paths``, best and most varied first: the first N of the result are a
    good pick of N photos for every N.

    Greedy: each step takes the photo with the best score after penalties for
    looking like (perceptual hash) or being taken shortly before/after a photo
    already chosen. Series members other than the best and flagged photos (blurry,
    badly exposed, screenshots …) only follow after the rest.

    ``embeddings`` (CLIP, unit length) recognise the same scene even when the
    photos differ in detail, e.g. the cake from two angles. With ``limit`` only the
    first photos are chosen (fast for large sets).
    """
    import numpy as np

    n = len(paths)
    if n <= 1:
        return list(paths)
    score = np.array([_score(ratings.get(p)) for p in paths], dtype=np.float64)
    for i, p in enumerate(paths):
        q = ratings.get(p)
        if _flagged(q):
            score[i] -= 100
        if q is not None and q.group is not None and not q.best_in_group:
            score[i] -= 60
    hashes = np.zeros(n, dtype=np.uint64)
    has_hash = np.zeros(n, dtype=bool)
    for i, p in enumerate(paths):
        q = ratings.get(p)
        if q is not None and q.metrics.phash:
            hashes[i] = np.uint64(int(q.metrics.phash, 16))
            has_hash[i] = True
    times = np.array([_when(infos.get(p)) for p in paths], dtype=np.float64)
    has_time = np.array([infos.get(p) is not None and infos[p].taken is not None for p in paths])
    span = float(times[has_time].max() - times[has_time].min()) if has_time.sum() > 1 else 0.0
    window = min(86400.0, max(120.0, span / 24))  # "same moment" for this folder
    emb = None
    if embeddings:
        dim = len(next(iter(embeddings.values())))
        emb = np.zeros((n, dim), dtype=np.float32)
        has_emb = np.zeros(n, dtype=bool)
        for i, p in enumerate(paths):
            e = embeddings.get(p)
            if e is not None:
                emb[i], has_emb[i] = e, True
    penalty = np.zeros(n)
    left = np.ones(n, dtype=bool)
    order: list[int] = []
    for _ in range(n if limit is None else min(n, limit)):
        value = np.where(left, score - penalty, -np.inf)
        k = int(np.argmax(value))
        order.append(k)
        left[k] = False
        if has_hash[k]:
            bits = np.unpackbits((hashes ^ hashes[k]).view(np.uint8).reshape(n, 8), axis=1).sum(axis=1)
            look = np.clip(1 - bits / 26.0, 0, 1) * has_hash  # 0 bits: same picture
            penalty = np.maximum(penalty, 45 * look)
        if has_time[k]:
            near = np.clip(1 - np.abs(times - times[k]) / window, 0, 1) * has_time
            penalty = np.maximum(penalty, 20 * near)
        if emb is not None and has_emb[k]:
            # cosine 0.82: same kind of picture; 0.95 and more: the same scene
            scene = np.clip((emb @ emb[k] - 0.82) / 0.13, 0, 1) * has_emb
            penalty = np.maximum(penalty, 45 * scene)
    return [paths[i] for i in order]


__all__ = [
    "MANY_PHOTOS",
    "auto_select",
    "diverse_order",
    "average_size_cm",
    "similar_photos",
    "suggested_count",
]
