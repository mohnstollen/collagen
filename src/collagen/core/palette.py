"""Colours that go with the photos (accent colour) and with the season."""

from __future__ import annotations

import colorsys

import numpy as np

#: per calendar page (0 = cover, 1 = January …): background tones of the season
SEASON = {
    0: ("#ffffff", "#f3efe7", "#2d3040"),
    1: ("#f2f6fa", "#dde8f2", "#3d5a80"),
    2: ("#f5f3f8", "#e4dff0", "#5e548e"),
    3: ("#f3f8ee", "#e1efd6", "#5a8f3c"),
    4: ("#fdf6ee", "#f9e3cf", "#d98a4b"),
    5: ("#f4f9ef", "#e3f1d9", "#6aa84f"),
    6: ("#fffaf0", "#fdecc8", "#e0a21b"),
    7: ("#f0f8fb", "#d6eef6", "#2a9d8f"),
    8: ("#fff8ec", "#fde5bd", "#e76f51"),
    9: ("#fbf6ee", "#f1e2c9", "#c08a3e"),
    10: ("#fbf2ea", "#f3d9c4", "#b5562b"),
    11: ("#f5f2ef", "#e6ddd5", "#7a5c45"),
    12: ("#f6f4f2", "#e8e1e1", "#a4161a"),
}


def _hex(rgb) -> str:
    r, g, b = (max(0, min(255, int(round(c)))) for c in rgb)
    return f"#{r:02x}{g:02x}{b:02x}"


def mix(color: str, other: str, t: float) -> str:
    a = np.array([int(color[i:i + 2], 16) for i in (1, 3, 5)], dtype=float)
    b = np.array([int(other[i:i + 2], 16) for i in (1, 3, 5)], dtype=float)
    return _hex(a + (b - a) * t)


def dominant_colors(images: list[np.ndarray], k: int = 6) -> list[tuple[str, float, float]]:
    """Main colours of uint8 RGB arrays (small previews): (hex, share, saturation),
    most frequent first. Uses k-means on a sample of all pixels."""
    import cv2

    samples = []
    for a in images:
        if a.size == 0:
            continue
        step = max(1, int((a.shape[0] * a.shape[1] / 4000) ** 0.5))
        samples.append(a[::step, ::step].reshape(-1, 3))
    if not samples:
        return []
    data = np.concatenate(samples).astype(np.float32)
    k = max(1, min(k, len(data)))
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0)
    cv2.setRNGSeed(7)
    _c, labels, centers = cv2.kmeans(data, k, None, crit, 3, cv2.KMEANS_PP_CENTERS)
    counts = np.bincount(labels.ravel(), minlength=k) / len(labels)
    out = []
    for c, share in zip(centers, counts):
        _h, light, sat = colorsys.rgb_to_hls(*(c / 255.0))
        out.append((_hex(c), float(share), float(sat if 0.08 < light < 0.92 else 0.0)))
    out.sort(key=lambda x: -x[1])
    return out


def accent_color(colors: list[tuple[str, float, float]]) -> str | None:
    """A clearly coloured, reasonably frequent colour of the photos."""
    good = [c for c in colors if c[2] > 0.18 and c[1] > 0.04]
    if not good:
        return None
    return max(good, key=lambda c: c[2] * (c[1] ** 0.5))[0]


def suggestions(colors: list[tuple[str, float, float]]) -> dict[str, list[str]]:
    """Background, frame and gradient proposals derived from the photo colours."""
    if not colors:
        return {"background": [], "frame": [], "gradient": []}
    acc = accent_color(colors)
    main = [c[0] for c in colors[:4]]
    if acc and acc not in main:
        main.insert(0, acc)
    light = [mix(c, "#ffffff", 0.85) for c in main]
    dark = [mix(c, "#000000", 0.55) for c in main[:2]]
    seen, bg = set(), []
    for c in light + dark:
        if c not in seen:
            seen.add(c)
            bg.append(c)
    frame = ["#ffffff"] + ([acc, mix(acc, "#000000", 0.3)] if acc else [mix(main[0], "#000000", 0.4)])
    base = acc or main[0]
    gradient = [mix(base, "#ffffff", 0.92), mix(base, "#ffffff", 0.7)]
    return {"background": bg[:6], "frame": frame, "gradient": gradient}
