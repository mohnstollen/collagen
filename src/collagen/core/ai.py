"""AI rating (on the NAS): CLIP image embeddings, an aesthetic score and photo
categories.

- CLIP ViT-B/32 (OpenAI, MIT licence) as ONNX export of the Immich project; only
  the image half runs here. Embeddings tell photos of the same scene apart from
  merely similar-looking ones.
- LAION aesthetic predictor v1 (MIT licence): a linear model on the embedding,
  roughly 1 (bad) … 10 (beautiful).
- Categories: the CLIP text side of a few descriptions, computed once with
  ``tools/make_clip_categories.py``. Screenshots, documents, receipts, photos of
  displays and accidental shots count as "unwanted in a collage".

Needs ``onnxruntime`` and the model file (the Docker image downloads it); without
them :func:`available` is False and the archive works as before.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

AI_VERSION = 1
DATA = Path(__file__).resolve().parents[1] / "data"
MODEL_FILE = "clip-vit-b-32-visual.onnx"
SIZE = 224
MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)
TAG_MIN = 0.30  # probability needed to name a category


def model_dir() -> Path:
    env = os.environ.get("COLLAGEN_MODELLE")
    if env:
        return Path(env)
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(Path.home(), ".cache")
    return Path(base) / "collagen" / "modelle"


def model_path() -> Path:
    return model_dir() / MODEL_FILE


def available() -> bool:
    try:
        import onnxruntime  # noqa: F401
    except ImportError:
        return False
    return model_path().is_file()


@dataclass
class AiResult:
    embedding: np.ndarray  # 512 floats, unit length
    aesthetic: float  # about 1..10
    tag: str  # German label of the most likely category ("" if unclear)
    junk: float  # probability of an unwanted category (screenshot, document, …)


def preprocess(img: Image.Image) -> np.ndarray:
    """Shortest side to 224 (bicubic), centre crop, normalise -> 1×3×224×224."""
    img = img.convert("RGB")
    if max(img.size) > 3 * SIZE:  # quick pre-shrink, the final resize is bicubic
        img = img.copy()
        img.thumbnail((3 * SIZE, 3 * SIZE), Image.Resampling.BILINEAR, reducing_gap=2.0)
    w, h = img.size
    s = SIZE / min(w, h)
    img = img.resize((max(SIZE, round(w * s)), max(SIZE, round(h * s))), Image.Resampling.BICUBIC)
    w, h = img.size
    left, top = (w - SIZE) // 2, (h - SIZE) // 2
    img = img.crop((left, top, left + SIZE, top + SIZE))
    arr = (np.asarray(img, dtype=np.float32) / 255.0 - MEAN) / STD
    return arr.transpose(2, 0, 1)[None].astype(np.float32)


class _Categories:
    def __init__(self):
        d = np.load(DATA / "clip_kategorien.npz")
        self.keys = [str(k) for k in d["keys"]]
        self.labels = [str(x) for x in d["labels"]]
        self.junk = d["junk"].astype(bool)
        self.emb = d["emb"].astype(np.float32)

    def classify(self, e: np.ndarray) -> tuple[str, float]:
        logits = 100.0 * (self.emb @ e)
        p = np.exp(logits - logits.max())
        p /= p.sum()
        k = int(np.argmax(p))
        return (self.labels[k] if p[k] >= TAG_MIN else ""), float(p[self.junk].sum())


class Rater:
    """Thread-safe: one ONNX session shared by the analysis threads."""

    def __init__(self, path: Path | None = None, threads: int = 1):
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads  # parallel photos instead of parallel layers
        opts.inter_op_num_threads = 1
        opts.log_severity_level = 3
        self.session = ort.InferenceSession(str(path or model_path()), opts, providers=["CPUExecutionProvider"])
        self.input = self.session.get_inputs()[0].name
        w = np.load(DATA / "aesthetic_vit_b_32.npz")
        self.aes_w = w["weight"].reshape(-1).astype(np.float32)
        self.aes_b = float(w["bias"].reshape(-1)[0])
        self.categories = _Categories()

    def embed(self, img: Image.Image) -> np.ndarray:
        e = self.session.run(None, {self.input: preprocess(img)})[0][0].astype(np.float32)
        return e / max(float(np.linalg.norm(e)), 1e-8)

    def rate(self, img: Image.Image) -> AiResult:
        e = self.embed(img)
        tag, junk = self.categories.classify(e)
        return AiResult(e, float(self.aes_w @ e + self.aes_b), tag, junk)


_rater: Rater | None = None
_lock = threading.Lock()


def get_rater() -> Rater | None:
    global _rater
    with _lock:
        if _rater is None and available():
            _rater = Rater()
        return _rater


def to_blob(e: np.ndarray) -> bytes:
    return np.asarray(e, dtype=np.float16).tobytes()


def from_blob(b: bytes | None) -> np.ndarray | None:
    if not b:
        return None
    e = np.frombuffer(b, dtype=np.float16).astype(np.float32)
    return e / max(float(np.linalg.norm(e)), 1e-8)


__all__ = ["AI_VERSION", "AiResult", "Rater", "available", "from_blob", "get_rater", "model_path", "to_blob"]
