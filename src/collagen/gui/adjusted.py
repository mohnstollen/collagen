"""Corrections and filters on the preview proxies (cached)."""

from __future__ import annotations

from collections import OrderedDict

import numpy as np
from PySide6.QtGui import QImage

from ..core.adjust import Adjust, apply_array

_cache: OrderedDict = OrderedDict()
_MAX = 64


def qimage_to_array(img: QImage) -> np.ndarray:
    img = img.convertToFormat(QImage.Format.Format_RGB888)
    w, h, bpl = img.width(), img.height(), img.bytesPerLine()
    buf = np.frombuffer(img.constBits(), dtype=np.uint8, count=bpl * h).reshape(h, bpl)
    return buf[:, : w * 3].reshape(h, w, 3).astype(np.float32) / 255.0


def array_to_qimage(a: np.ndarray) -> QImage:
    data = np.ascontiguousarray((np.clip(a, 0, 1) * 255.0 + 0.5).astype(np.uint8))
    h, w = data.shape[:2]
    return QImage(data.data, w, h, w * 3, QImage.Format.Format_RGB888).copy()


def adjusted(img: QImage | None, adj: Adjust | None) -> QImage | None:
    """``img`` with ``adj`` applied; results are cached per image and setting."""
    if img is None or adj is None or adj.neutral:
        return img
    key = (img.cacheKey(), img.width(), img.height(), adj)
    hit = _cache.get(key)
    if hit is not None:
        _cache.move_to_end(key)
        return hit
    out = array_to_qimage(apply_array(qimage_to_array(img), adj))
    _cache[key] = out
    while len(_cache) > _MAX:
        _cache.popitem(last=False)
    return out
