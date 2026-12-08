"""Free-text search in the photo archive ("Trabi", "Sonnenuntergang am See").

The NAS stores a CLIP image embedding per photo. On the laptop, a multilingual
text model maps the search text into the same space; the photos whose embedding
points the same way match.

- Text model: ``sentence-transformers/clip-ViT-B-32-multilingual-v1`` (Apache-2.0),
  a multilingual DistilBERT trained to imitate the text half of OpenAI's CLIP
  ViT-B/32 – the image model the NAS uses. German, English and about 50 other
  languages work. The 8-bit ONNX export of the model page (135 MB) is downloaded
  once into the model folder, pinned to a revision and checked by SHA-256.
- Query: the mean of the text itself and "ein Foto von <text>" (single words
  like "Affe" match much more reliably with the sentence around them).
- Relevance: similarity to the query minus similarity to a neutral text
  ("etwas"). Some photos resemble every text a little more than others; the
  difference removes that and makes one threshold work for all searches.
- Example photos ("find similar"): similarity of the image embeddings to the
  mean of the examples. Needs no text model. With a text as well, both count
  half – on car photos that found the right make best of all (text alone, one
  example alone, three examples alone).
- Relevance is scaled so that 1.0 is the threshold of "normal" for text and
  examples alike. Besides the fixed minimum, a photo has to come reasonably
  close to the best matches of the scope: searching "Mercedes" among photos of a
  car meeting, every car resembles "Mercedes" a little; the cut keeps those
  that resemble it about as much as the best ones (on car photos: precision
  10 % -> 45 % at 92 % recall; for searches with few matches nothing changes).

Needs ``onnxruntime`` and ``tokenizers``.
"""

from __future__ import annotations

import hashlib
import json
import struct
import threading
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

from .ai import model_dir

REPO = "sentence-transformers/clip-ViT-B-32-multilingual-v1"
REVISION = "58edf8cada9e398793dca955574a48cbb7f18be2"


@dataclass(frozen=True)
class ModelFile:
    name: str  # file name in the model folder
    source: str  # path in the repository
    sha256: str
    size: int

    @property
    def url(self) -> str:
        return f"https://huggingface.co/{REPO}/resolve/{REVISION}/{self.source}"


FILES = [
    ModelFile("clip-mehrsprachig-text.onnx", "onnx/model_quint8_avx2.onnx",
              "fbc8fbeaa5237d96bd1bf430057c70d34de8334a463e933a5faa305f6caeed9c", 135377779),
    ModelFile("clip-mehrsprachig-tokenizer.json", "tokenizer.json",
              "5b4e1a8171c81dfd666ae40265b9530c6e0b3d53923fe8ac493dcc84229adf81", 1961847),
    ModelFile("clip-mehrsprachig-dense.safetensors", "2_Dense/model.safetensors",
              "d12568dc7300970a4d3dbb49068ad16cd89b99840b74b026f8e48071e9414f74", 1572984),
]
DOWNLOAD_SIZE = sum(f.size for f in FILES)
TEMPLATE = "ein Foto von {}"
NEUTRAL = "etwas"
MAX_TOKENS = 64

# scale of the relevance: text = (similarity - similarity to "etwas") / TEXT_UNIT;
# examples = (cosine - IMAGE_BASE) / (IMAGE_UNIT - IMAGE_BASE). Measured on test
# photos and 1600 car photos: unrelated photos of the same kind have a cosine of
# about 0.6, the same car model about 0.78.
TEXT_UNIT = 0.019
IMAGE_BASE = 0.60
IMAGE_UNIT = 0.76
REFERENCE = 5  # the cut is measured from the 5th best photo (one odd photo does not decide)


@dataclass(frozen=True)
class Level:
    key: str
    label: str
    minimum: float  # relevance needed in any case
    margin: float | None  # at most this far below the best matches (None: no such cut)


# "normal": about 19 of 20 wanted photos on the test photos
LEVELS = [Level("weit", "Weit – mehr Treffer, auch unsichere", 0.63, None),
          Level("normal", "Normal", 1.0, 2.1),
          Level("eng", "Eng – nur ziemlich sichere Treffer", 1.47, 1.6)]
DEFAULT_LEVEL = "normal"
VERY_GOOD = 1.47
GOOD = 1.0


def level(key: str) -> Level:
    return next((lv for lv in LEVELS if lv.key == key), None) or next(lv for lv in LEVELS if lv.key == DEFAULT_LEVEL)


def cutoff(relevance: dict[str, float], key: str, exclude=()) -> float:
    """Minimum relevance for strictness ``key`` among these photos (the example
    photos themselves, in ``exclude``, do not count as best matches)."""
    lv = level(key)
    if lv.margin is None:
        return lv.minimum
    scores = sorted((v for r, v in relevance.items() if r not in exclude), reverse=True)
    if not scores:
        return lv.minimum
    return max(lv.minimum, scores[min(REFERENCE, len(scores)) - 1] - lv.margin)


def missing_packages() -> list[str]:
    """Python packages the search needs but are not installed."""
    out = []
    for mod in ("onnxruntime", "tokenizers"):
        try:
            __import__(mod)
        except ImportError:
            out.append(mod)
    return out


def model_ready(folder: Path | None = None) -> bool:
    folder = folder or model_dir()
    return all((folder / f.name).is_file() for f in FILES)


class DownloadCancelled(Exception):
    pass


def download(folder: Path | None = None, progress: Callable[[int, int], None] | None = None,
             cancelled: Callable[[], bool] | None = None, opener=urllib.request.urlopen) -> None:
    """Fetch the text model once (about 139 MB); every file is checked by SHA-256.
    ``progress(done, total)`` is called now and then from the calling thread."""
    folder = folder or model_dir()
    folder.mkdir(parents=True, exist_ok=True)
    done = 0
    for f in FILES:
        dst = folder / f.name
        if dst.is_file():
            done += f.size
            continue
        tmp = dst.with_name(dst.name + ".part")
        h = hashlib.sha256()
        try:
            with opener(f.url, timeout=60) as r, open(tmp, "wb") as out:
                while chunk := r.read(1 << 18):
                    if cancelled is not None and cancelled():
                        raise DownloadCancelled()
                    h.update(chunk)
                    out.write(chunk)
                    done += len(chunk)
                    if progress is not None:
                        progress(done, DOWNLOAD_SIZE)
            if h.hexdigest() != f.sha256:
                raise OSError(f"Prüfsumme von {f.source} stimmt nicht – Download beschädigt?")
            tmp.replace(dst)
        finally:
            tmp.unlink(missing_ok=True)


def _read_dense(path: Path) -> np.ndarray:
    """The 512×768 projection of the model (safetensors: 8-byte header length,
    JSON header, raw little-endian data)."""
    raw = path.read_bytes()
    n = struct.unpack("<Q", raw[:8])[0]
    header = json.loads(raw[8:8 + n])
    info = next(v for k, v in header.items() if k != "__metadata__")
    if info["dtype"] != "F32":
        raise ValueError(f"unerwartetes Format {info['dtype']}")
    a, b = info["data_offsets"]
    return np.frombuffer(raw[8 + n + a:8 + n + b], dtype="<f4").reshape(info["shape"]).astype(np.float32)


class TextEncoder:
    """Search text -> unit vector in the CLIP image space."""

    def __init__(self, folder: Path | None = None, threads: int = 2):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        folder = folder or model_dir()
        names = {f.source: folder / f.name for f in FILES}
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        opts.log_severity_level = 3
        self.session = ort.InferenceSession(str(names["onnx/model_quint8_avx2.onnx"]), opts,
                                            providers=["CPUExecutionProvider"])
        self.tokenizer = Tokenizer.from_file(str(names["tokenizer.json"]))
        self.tokenizer.enable_truncation(MAX_TOKENS)
        self.tokenizer.no_padding()
        self.dense = _read_dense(names["2_Dense/model.safetensors"])
        self._lock = threading.Lock()
        self._cache: dict[str, np.ndarray] = {}
        self.neutral = self.query(NEUTRAL)

    def encode(self, text: str) -> np.ndarray:
        enc = self.tokenizer.encode(text)
        ids = np.array([enc.ids], dtype=np.int64)
        mask = np.array([enc.attention_mask], dtype=np.int64)
        with self._lock:
            hidden = self.session.run(None, {"input_ids": ids, "attention_mask": mask})[0]
        pooled = (hidden * mask[..., None]).sum(axis=1) / max(int(mask.sum()), 1)  # mean over the tokens
        v = (pooled @ self.dense.T)[0].astype(np.float32)
        return v / max(float(np.linalg.norm(v)), 1e-8)

    def query(self, text: str) -> np.ndarray:
        text = " ".join(text.split())
        if text not in self._cache:
            v = self.encode(text) + self.encode(TEMPLATE.format(text))
            self._cache[text] = v / max(float(np.linalg.norm(v)), 1e-8)
        return self._cache[text]


def example_vector(embeddings) -> np.ndarray | None:
    """Mean direction of the example photos' embeddings."""
    vs = [v for v in embeddings if v is not None]
    if not vs:
        return None
    v = np.mean(np.stack(vs), axis=0)
    return v / max(float(np.linalg.norm(v)), 1e-8)


def relevance(encoder, text: str, embeddings: dict[str, np.ndarray],
              example: np.ndarray | None = None) -> dict[str, float]:
    """{rel: relevance} for the photos with an embedding; higher is better, 1.0
    is the threshold of "normal". ``encoder`` (needs ``query(text)`` and
    ``neutral``) is only used with a text; ``example`` from :func:`example_vector`."""
    text = " ".join(text.split())
    if not embeddings or (not text and example is None):
        return {}
    rels = list(embeddings)
    mat = np.stack([embeddings[r] for r in rels])
    parts = []
    if text:
        parts.append((mat @ encoder.query(text) - mat @ encoder.neutral) / TEXT_UNIT)
    if example is not None:
        parts.append((mat @ example - IMAGE_BASE) / (IMAGE_UNIT - IMAGE_BASE))
    scores = np.mean(parts, axis=0)
    return {r: float(s) for r, s in zip(rels, scores)}


_encoder: TextEncoder | None = None
_encoder_lock = threading.Lock()


def get_encoder() -> TextEncoder:
    """The shared encoder; loads the model on first use (about a second)."""
    global _encoder
    with _encoder_lock:
        if _encoder is None:
            _encoder = TextEncoder()
        return _encoder


__all__ = ["DOWNLOAD_SIZE", "FILES", "LEVELS", "DownloadCancelled", "TextEncoder", "cutoff", "download",
           "example_vector", "get_encoder", "level", "missing_packages", "model_ready", "relevance"]
