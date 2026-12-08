"""Quality analysis for the photo pool (pre-selection, stage 1).

Measures sharpness, exposure and a perceptual hash per photo, groups duplicates
and burst series, and derives hints. Nothing is ever removed automatically.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

import cv2
import imagehash
import numpy as np
from PIL import Image

from .photos import PhotoInfo, file_key, load_proxy

ANALYSIS_VERSION = 2  # 2: faces
ANALYSIS_SIZE = 1024


@dataclass
class Metrics:
    """Raw per-photo measurements (independent of the other photos)."""

    sharpness: float  # variance of the Laplacian, best tile
    dark: float  # fraction of nearly black pixels
    bright: float  # fraction of nearly white pixels
    mean: float  # mean luminance 0..255
    contrast: float  # luminance standard deviation
    phash: str  # 64-bit perceptual hash, hex
    faces: list = field(default_factory=list)  # [x, y, w, h, score], normalised, largest first
    # AI rating from the photo archive (NAS), None if not rated
    aesthetic: float | None = None  # about 1 (bad) .. 10 (beautiful)
    junk: float | None = None  # probability of screenshot, document, receipt, display, accident
    tag: str = ""  # category, e.g. "Landschaft"


@dataclass
class Quality:
    """Assessment of a photo relative to the whole import."""

    metrics: Metrics
    score: float  # 0..100, higher is better
    blurry: bool = False
    dark: bool = False
    bright: bool = False
    group: int | None = None  # id of the duplicate/series group (None = unique)
    group_size: int = 1
    best_in_group: bool = True
    hints: list[str] = field(default_factory=list)
    junk: bool = False  # AI: probably a screenshot, document, receipt, …


def measure(img: Image.Image) -> Metrics:
    """Measure an upright RGB image (ideally ~1024 px on the long side)."""
    rgb = np.asarray(img.convert("RGB"))
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    h, w = gray.shape
    scale = ANALYSIS_SIZE / max(h, w)
    if scale < 1:
        gray = cv2.resize(gray, (max(1, round(w * scale)), max(1, round(h * scale))), interpolation=cv2.INTER_AREA)
        h, w = gray.shape
    lap = cv2.Laplacian(gray, cv2.CV_64F)
    # best tile: a sharp subject in front of a blurred background counts as sharp
    tiles = []
    n = 4
    for i in range(n):
        for j in range(n):
            t = lap[i * h // n : (i + 1) * h // n, j * w // n : (j + 1) * w // n]
            if t.size:
                tiles.append(float(t.var()))
    tiles.sort(reverse=True)
    sharp = float(np.mean(tiles[:2])) if tiles else 0.0
    total = gray.size
    dark = float(np.count_nonzero(gray <= 8)) / total
    bright = float(np.count_nonzero(gray >= 247)) / total
    ph = str(imagehash.phash(Image.fromarray(gray)))
    from .faces import detect_faces

    faces = detect_faces(rgb if max(rgb.shape[:2]) <= 1400 else _shrink(rgb, ANALYSIS_SIZE))
    return Metrics(sharp, dark, bright, float(gray.mean()), float(gray.std()), ph, faces)


def _shrink(rgb: np.ndarray, size: int) -> np.ndarray:
    h, w = rgb.shape[:2]
    s = size / max(h, w)
    return cv2.resize(rgb, (max(1, round(w * s)), max(1, round(h * s))), interpolation=cv2.INTER_AREA)


def hamming(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")


class AnalysisCache:
    """SQLite cache keyed by path + modification time + size."""

    def __init__(self, path: Path | None = None):
        if path is None:
            base = os.environ.get("XDG_CACHE_HOME") or os.path.join(Path.home(), ".cache")
            path = Path(base) / "collagen" / "analysis.sqlite"
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.execute("CREATE TABLE IF NOT EXISTS metrics (key TEXT PRIMARY KEY, version INT, data TEXT)")
        self._db.commit()

    def get(self, key: str) -> Metrics | None:
        with self._lock:
            row = self._db.execute("SELECT version, data FROM metrics WHERE key = ?", (key,)).fetchone()
        if row is None or row[0] != ANALYSIS_VERSION:
            return None
        return Metrics(**json.loads(row[1]))

    def put(self, key: str, m: Metrics) -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO metrics VALUES (?, ?, ?)", (key, ANALYSIS_VERSION, json.dumps(asdict(m)))
            )
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()


def measure_file(path: Path, cache: AnalysisCache | None = None) -> Metrics:
    from .archive import lookup

    hit = lookup(path)  # analysed on the NAS (possibly with AI rating): always the newest
    if hit is not None and hit[1].metrics is not None:
        return hit[1].metrics
    key = file_key(path)
    if cache is not None:
        m = cache.get(key)
        if m is not None:
            return m
    m = measure(load_proxy(path, ANALYSIS_SIZE))
    if cache is not None:
        cache.put(key, m)
    return m


def _percentile_ranks(values: list[float]) -> list[float]:
    if len(values) <= 1:
        return [1.0] * len(values)
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    for r, i in enumerate(order):
        ranks[i] = r / (len(values) - 1)
    return ranks


def group_duplicates(
    hashes: list[str], times: list[datetime | None], strict: int = 10, burst: int = 18, burst_seconds: float = 3.0
) -> list[int]:
    """Union-find over near-identical hashes, or similar hashes taken seconds apart."""
    n = len(hashes)
    parent = list(range(n))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(n):
        for j in range(i + 1, n):
            d = hamming(hashes[i], hashes[j])
            close_in_time = (
                times[i] is not None
                and times[j] is not None
                and abs((times[i] - times[j]).total_seconds()) <= burst_seconds
            )
            if d <= strict or (close_in_time and d <= burst):
                parent[find(i)] = find(j)
    return [find(i) for i in range(n)]


def assess(infos: list[PhotoInfo], metrics: list[Metrics]) -> list[Quality]:
    """Rate photos relative to each other and group duplicates/series."""
    n = len(infos)
    if n == 0:
        return []
    sharp = [m.sharpness for m in metrics]
    sharp_rank = _percentile_ranks(sharp)
    median_sharp = float(np.median(sharp))
    mp_rank = _percentile_ranks([i.megapixels for i in infos])
    rated = [i for i, m in enumerate(metrics) if m.aesthetic is not None]
    aes_rank = dict(zip(rated, _percentile_ranks([metrics[i].aesthetic for i in rated])))

    results: list[Quality] = []
    for i, (info, m) in enumerate(zip(infos, metrics)):
        hints = []
        # clearly blurred: very low absolute value, or far below the rest of the folder
        blurry = m.sharpness < 15 or (n >= 4 and m.sharpness < 0.25 * median_sharp)
        dark = m.dark > 0.35 or m.mean < 45
        bright = m.bright > 0.30 or m.mean > 225
        if dark:  # a dark photo has little contrast; "blurry" would be misleading
            blurry = False
        if blurry:
            hints.append("unscharf")
        if dark:
            hints.append("zu dunkel")
        if bright:
            hints.append("überbelichtet")
        exposure = 1.0 - min(1.0, 1.5 * max(0.0, m.dark - 0.05) + 1.5 * max(0.0, m.bright - 0.05))
        exposure *= min(1.0, m.contrast / 40.0)
        score = 100 * (0.5 * sharp_rank[i] + 0.3 * exposure + 0.2 * mp_rank[i])
        junk = False
        if m.aesthetic is not None:
            # AI: half technical quality, half beauty (absolute and within the folder)
            beauty = 0.5 * min(1.0, max(0.0, (m.aesthetic - 3.5) / 3.0)) + 0.5 * aes_rank[i]
            score = 0.5 * score + 50 * beauty
            if (m.junk or 0.0) >= 0.5:
                junk = True
                score *= 0.4
                hints.append(f"{m.tag}?" if m.tag else "Screenshot/Dokument?")
        if blurry:
            score *= 0.5
        results.append(Quality(m, round(score, 1), blurry, dark, bright, hints=hints, junk=junk))

    roots = group_duplicates([m.phash for m in metrics], [i.taken for i in infos])
    members: dict[int, list[int]] = {}
    for i, r in enumerate(roots):
        members.setdefault(r, []).append(i)
    gid = 0
    for idx in members.values():
        if len(idx) < 2:
            continue
        gid += 1
        best = max(idx, key=lambda i: results[i].score)
        for i in idx:
            q = results[i]
            q.group, q.group_size, q.best_in_group = gid, len(idx), i == best
            q.hints.append(f"Serie {gid}: {'bestes von ' if i == best else 'eins von '}{len(idx)}")
    return results


def measure_many(paths: list[Path], cache: AnalysisCache | None = None, workers: int | None = None, progress=None):
    """Measure several photos in parallel; returns {path: Metrics} (failures omitted)."""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    out: dict[Path, Metrics] = {}
    workers = workers or max(1, min(8, (os.cpu_count() or 2) - 1))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futures = {ex.submit(measure_file, p, cache): p for p in paths}
        for done, fut in enumerate(as_completed(futures), start=1):
            try:
                out[futures[fut]] = fut.result()
            except Exception:  # noqa: BLE001 - unreadable file: no hints for it
                pass
            if progress:
                progress(done, len(paths))
    return out
