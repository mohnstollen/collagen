"""Smart crop: find faces and choose the visible part of a photo so that they stay
in the picture.

Faces are detected with YuNet (OpenCV Model Zoo, MIT licence, shipped in
``data/``) on the small analysis copy of each photo and stored as normalised
boxes ``[x, y, w, h, score]`` (0..1, relative to the upright photo).
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Sequence

import numpy as np

MODEL_PATH = Path(__file__).resolve().parents[1] / "data" / "face_detection_yunet_2023mar.onnx"
SCORE_MIN = 0.8
MIN_AREA = 0.0004  # ignore faces smaller than 2 % × 2 % of the photo (crowds, posters)
MAX_FACES = 24
STEPS = 96  # window positions tried along the free axis

Face = Sequence[float]  # x, y, w, h, score (normalised)

_local = threading.local()


def available() -> bool:
    try:
        import cv2
    except ImportError:  # pragma: no cover - opencv is a dependency
        return False
    return MODEL_PATH.exists() and hasattr(cv2, "FaceDetectorYN")


def _detector():
    det = getattr(_local, "detector", None)
    if det is None:
        import cv2

        try:
            cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)
        except AttributeError:  # pragma: no cover
            pass
        det = cv2.FaceDetectorYN.create(str(MODEL_PATH), "", (320, 320), SCORE_MIN, 0.3, 5000)
        _local.detector = det
    return det


def detect_faces(rgb: np.ndarray) -> list[list[float]]:
    """Faces in an upright RGB image (uint8, ideally ~1000 px on the long side),
    largest first. Returns ``[]`` if the detector is not available."""
    if not available() or rgb.ndim != 3 or rgb.shape[0] < 16 or rgb.shape[1] < 16:
        return []
    h, w = rgb.shape[:2]
    det = _detector()
    det.setInputSize((w, h))
    _n, found = det.detect(np.ascontiguousarray(rgb[:, :, ::-1]))
    if found is None:
        return []
    faces = []
    for row in found:
        x, y, fw, fh, score = float(row[0]), float(row[1]), float(row[2]), float(row[3]), float(row[-1])
        x0, y0 = max(0.0, x / w), max(0.0, y / h)
        x1, y1 = min(1.0, (x + fw) / w), min(1.0, (y + fh) / h)
        if x1 <= x0 or y1 <= y0 or (x1 - x0) * (y1 - y0) < MIN_AREA or score < SCORE_MIN:
            continue
        faces.append([round(x0, 4), round(y0, 4), round(x1 - x0, 4), round(y1 - y0, 4), round(score, 3)])
    faces.sort(key=lambda f: -f[2] * f[3])
    return faces[:MAX_FACES]


# ---------------------------------------------------------------- crop choice


def _window(photo_aspect: float, cell_aspect: float) -> tuple[str | None, float]:
    """Free axis ("x"/"y") and relative window length for a cover fit."""
    if photo_aspect <= 0 or cell_aspect <= 0:
        return None, 1.0
    if photo_aspect > cell_aspect:
        f = cell_aspect / photo_aspect
        return ("x", f) if f < 0.999 else (None, 1.0)
    f = photo_aspect / cell_aspect
    return ("y", f) if f < 0.999 else (None, 1.0)


def _boxes(faces: Sequence[Face], axis: str, pad_before: float, pad_after: float) -> list[tuple[float, float, float]]:
    """Face extents along ``axis`` with padding (in face sizes) and their weight."""
    out = []
    for x, y, w, h, *rest in faces:
        score = rest[0] if rest else 1.0
        start, size = (x, w) if axis == "x" else (y, h)
        out.append((start - pad_before * size, start + (1 + pad_after) * size, w * h * score))
    return out


def _coverage(u0: float, f: float, boxes) -> float:
    total = 0.0
    for a, b, weight in boxes:
        visible = max(0.0, min(b, u0 + f) - max(a, u0))
        total += weight * visible / (b - a)
    return total


def _best_window(f: float, boxes, centres, target: float) -> tuple[float, float]:
    """Best window start along the free axis and the covered share of the weight."""
    total = sum(w for _a, _b, w in boxes)
    if total <= 0:
        return (1.0 - f) / 2, 1.0
    positions = [k * (1.0 - f) / STEPS for k in range(STEPS + 1)]
    scores = [_coverage(u, f, boxes) for u in positions]
    best = max(scores)
    good = [u for u, s in zip(positions, scores) if s >= best - 1e-3 * total]

    def composition(u: float) -> float:
        # among equally good windows: faces near the target position in the frame
        num = den = 0.0
        for (a, b, weight), c in zip(boxes, centres):
            if u <= c <= u + f:
                num += weight * c
                den += weight
        if den == 0:
            return abs(u + f / 2 - 0.5)
        return abs(num / den - (u + f * target))

    u0 = min(good, key=composition)
    return u0, best / total


def auto_crop(pw: float, ph: float, cell_aspect: float, faces: Sequence[Face] | None):
    """:class:`Crop` for a photo shown in a cell of ``cell_aspect`` that keeps the
    faces (with some room for hair and chin) in the picture. Without faces: centred."""
    from .render import Crop

    if not faces:
        return Crop()
    axis, f = _window(pw / ph, cell_aspect)
    if axis is None:
        return Crop()
    if axis == "x":
        boxes = _boxes(faces, "x", 0.3, 0.3)
        centres = [x + w / 2 for x, _y, w, _h, *_ in faces]
        target = 0.5
    else:
        boxes = _boxes(faces, "y", 0.6, 0.5)  # hair above, chin and neck below
        centres = [y + h / 2 for _x, y, _w, h, *_ in faces]
        target = 0.42  # eyes slightly above the middle
    u0, _cov = _best_window(f, boxes, centres, target)
    c = u0 + f / 2
    return Crop(1.0, c, 0.5) if axis == "x" else Crop(1.0, 0.5, c)


def face_cut(photo_aspect: float, cell_aspect: float, faces: Sequence[Face] | None) -> float:
    """Share (0..1, weighted by face size) of the faces that cannot be shown in a
    cell of ``cell_aspect`` even with the best crop. 0 = every face fits."""
    if not faces:
        return 0.0
    axis, f = _window(photo_aspect, cell_aspect)
    if axis is None:
        return 0.0
    boxes = _boxes(faces, axis, 0.1, 0.1)
    centres = [(a + b) / 2 for a, b, _w in boxes]
    _u0, cov = _best_window(f, boxes, centres, 0.5)
    return max(0.0, 1.0 - cov)
