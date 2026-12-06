"""Non-destructive colour corrections and filters.

An :class:`Adjust` is a set of parameters; the original files are never changed.
The style carries one for the whole collage (or calendar) – the "uniform
filter" – and a project can add one per photo. Both are combined with
:meth:`Adjust.combine` and applied with :func:`apply_adjust` in the export and,
on the proxies, in the preview.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields

import numpy as np
from PIL import Image

FILTERS = {
    "none": "kein Filter",
    "bw": "Schwarz-Weiß",
    "sepia": "Sepia",
    "vintage": "Vintage",
    "warm": "Sommer (warm)",
    "cool": "Winter (kühl)",
    "fade": "Matt (verblasst)",
}

_LUMA = np.array([0.299, 0.587, 0.114], dtype=np.float32)


@dataclass(frozen=True)
class Adjust:
    brightness: float = 0.0  # -100 … 100
    contrast: float = 0.0
    saturation: float = 0.0
    warmth: float = 0.0
    auto: bool = False  # automatic levels and white balance
    filter: str = "none"
    amount: float = 100.0  # filter strength 0 … 100

    @property
    def neutral(self) -> bool:
        return self == Adjust()

    def to_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v != getattr(Adjust(), k)}

    @classmethod
    def from_dict(cls, d: dict | None) -> "Adjust":
        if not d:
            return cls()
        names = {f.name for f in fields(cls)}
        a = cls(**{k: v for k, v in d.items() if k in names})
        return a if a.filter in FILTERS else cls(**{**asdict(a), "filter": "none"})

    def combine(self, photo: "Adjust | None") -> "Adjust":
        """Style-wide adjustment plus the photo's own (values add, the photo's
        filter wins if it has one)."""
        if photo is None or photo.neutral:
            return self
        if self.neutral:
            return photo

        def clamp(v):
            return max(-100.0, min(100.0, v))

        own = photo.filter != "none"
        return Adjust(
            clamp(self.brightness + photo.brightness),
            clamp(self.contrast + photo.contrast),
            clamp(self.saturation + photo.saturation),
            clamp(self.warmth + photo.warmth),
            self.auto or photo.auto,
            photo.filter if own else self.filter,
            photo.amount if own else self.amount,
        )

    def describe(self) -> str:
        parts = []
        if self.filter != "none":
            parts.append(FILTERS[self.filter] + (f" {self.amount:.0f} %" if self.amount < 100 else ""))
        if self.auto:
            parts.append("Auto")
        for name, label in (("brightness", "Helligkeit"), ("contrast", "Kontrast"),
                            ("saturation", "Sättigung"), ("warmth", "Wärme")):
            v = getattr(self, name)
            if v:
                parts.append(f"{label} {v:+.0f}")
        return ", ".join(parts) or "keine"


def _auto(a: np.ndarray) -> np.ndarray:
    """Stretch the tonal range and pull the colour cast halfway to grey."""
    small = a[:: max(1, a.shape[0] // 256), :: max(1, a.shape[1] // 256)]
    lum = small @ _LUMA
    lo, hi = np.percentile(lum, (0.5, 99.5))
    if hi - lo > 0.05:
        a = (a - lo) / (hi - lo)
    means = small.reshape(-1, 3).mean(axis=0)
    gray = float(means.mean())
    gains = 1.0 + 0.5 * (gray / np.maximum(means, 1e-3) - 1.0)
    return a * np.clip(gains, 0.8, 1.25).astype(np.float32)


def apply_array(a: np.ndarray, adj: Adjust) -> np.ndarray:
    """Apply to a float32 RGB array in 0…1 (returned clipped to 0…1)."""
    if adj.auto:
        a = _auto(a)
    if adj.warmth:
        w = adj.warmth / 100.0
        a = a * np.array([1 + 0.12 * w, 1 + 0.02 * w, 1 - 0.12 * w], dtype=np.float32)
    if adj.brightness:  # gamma keeps black and white in place
        a = np.clip(a, 0.0, 1.0) ** (2.0 ** (-adj.brightness / 100.0))
    if adj.contrast:
        c = adj.contrast / 100.0
        k = 1 + c if c > 0 else 1 + 0.8 * c
        a = 0.5 + (a - 0.5) * k
    if adj.saturation:
        lum = (a @ _LUMA)[..., None]
        a = lum + (a - lum) * (1 + adj.saturation / 100.0)
    if adj.filter != "none" and adj.amount > 0:
        a = np.clip(a, 0.0, 1.0)
        f = _filter(a, adj.filter)
        t = adj.amount / 100.0
        a = f if t >= 1 else a + (f - a) * t
    return np.clip(a, 0.0, 1.0)


def _filter(a: np.ndarray, name: str) -> np.ndarray:
    lum = (a @ _LUMA)[..., None]
    if name == "bw":
        return np.clip(0.5 + (lum - 0.5) * 1.12, 0, 1).repeat(3, axis=2)
    if name == "sepia":
        tone = np.array([1.07, 0.88, 0.66], dtype=np.float32)
        return np.clip(lum * tone + np.array([0.03, 0.02, 0.0], dtype=np.float32), 0, 1)
    if name == "vintage":
        x = lum + (a - lum) * 0.7  # less colour
        x = x * np.array([1.06, 1.0, 0.86], dtype=np.float32) + np.array([0.02, 0.01, 0.03], dtype=np.float32)
        x = 0.07 + x * 0.86  # lifted blacks, softer whites
        h, w = a.shape[:2]
        yy, xx = np.ogrid[:h, :w]
        r = ((xx - w / 2) / (w / 2)) ** 2 + ((yy - h / 2) / (h / 2)) ** 2
        return x * (1 - 0.18 * np.clip(r - 0.35, 0, 1))[..., None].astype(np.float32)
    if name == "warm":
        x = a * np.array([1.08, 1.02, 0.88], dtype=np.float32)
        lum2 = (x @ _LUMA)[..., None]
        return lum2 + (x - lum2) * 1.12
    if name == "cool":
        x = a * np.array([0.92, 0.99, 1.1], dtype=np.float32)
        lum2 = (x @ _LUMA)[..., None]
        return lum2 + (x - lum2) * 0.9
    if name == "fade":
        x = lum + (a - lum) * 0.8
        return 0.1 + x * 0.82
    return a


def apply_adjust(img: Image.Image, adj: Adjust | None) -> Image.Image:
    """Apply ``adj`` to an RGB image (returns the image itself if neutral)."""
    if adj is None or adj.neutral:
        return img
    a = np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0
    out = apply_array(a, adj)
    return Image.fromarray((out * 255.0 + 0.5).astype(np.uint8), "RGB")
