"""Preview proxies: small sRGB copies of the photos, cached in memory and on disk."""

from __future__ import annotations

import hashlib
import os
from collections import OrderedDict
from pathlib import Path

from PIL import Image
from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
from PySide6.QtGui import QImage

from ..core.photos import file_key, load_proxy

PROXY_SIZE = 1600


def cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(Path.home(), ".cache")
    return Path(base) / "collagen" / "proxies"


def pil_to_qimage(img: Image.Image) -> QImage:
    img = img.convert("RGB")
    data = img.tobytes("raw", "RGB")
    q = QImage(data, img.width, img.height, img.width * 3, QImage.Format.Format_RGB888)
    return q.copy()


def build_proxy(path: Path, size: int = PROXY_SIZE) -> Image.Image:
    """Load the proxy from the disk cache or create it."""
    try:
        suffix = "" if size == PROXY_SIZE else f"@{size}"
        key = hashlib.sha1((file_key(path) + suffix).encode()).hexdigest()
    except OSError:
        key = None
    cached = cache_dir() / f"{key}.jpg" if key else None
    if cached and cached.exists():
        try:
            with Image.open(cached) as im:
                return im.convert("RGB")
        except OSError:
            pass
    img = _from_archive(path, size)
    if img is not None:
        return img  # already on the NAS: no copy in the local cache needed
    img = load_proxy(path, size).convert("RGB")
    if cached:
        try:
            cached.parent.mkdir(parents=True, exist_ok=True)
            tmp = cached.with_suffix(".tmp")
            img.save(tmp, "JPEG", quality=88)
            os.replace(tmp, cached)
        except OSError:
            pass
    return img


def _from_archive(path: Path, size: int) -> Image.Image | None:
    """The preview the NAS made, if it is large enough."""
    from ..core.archive import lookup

    try:
        hit = lookup(path)
        if hit is None:
            return None
        archive, e = hit
        if e.preview < min(size, max(e.width, e.height)):
            return None
        pv = archive.preview_path(e)
        with Image.open(pv) as im:
            img = im.convert("RGB")
    except (OSError, ValueError):
        return None
    if max(img.size) > size:
        img.thumbnail((size, size), Image.Resampling.LANCZOS)
    return img


class _Job(QRunnable):
    def __init__(self, cache: "ProxyCache", path: Path):
        super().__init__()
        self.cache, self.path = cache, path

    def run(self) -> None:
        try:
            result, error = pil_to_qimage(build_proxy(self.path, self.cache.size)), ""
        except Exception as exc:  # noqa: BLE001
            result, error = QImage(), str(exc)
        try:
            self.cache._loaded.emit(self.path, result, error)
        except RuntimeError:  # the window was closed meanwhile
            pass


class ProxyCache(QObject):
    """Asynchronous proxy loader. ``ready(path)`` fires when a proxy is available.

    Keeps at most ``max_bytes`` of images in memory (least recently used ones are
    dropped and reloaded from the disk cache when needed again)."""

    ready = Signal(object)
    failed = Signal(object, str)
    _loaded = Signal(object, QImage, str)

    def __init__(self, parent=None, size: int = PROXY_SIZE, max_bytes: int = 900_000_000):
        super().__init__(parent)
        self.size, self.max_bytes = size, max_bytes
        self._images: OrderedDict[Path, QImage] = OrderedDict()
        self._bytes = 0
        self._pending: set[Path] = set()
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max(2, (os.cpu_count() or 2) - 1))
        self._loaded.connect(self._on_loaded)

    def get(self, path: Path) -> QImage | None:
        img = self._images.get(path)
        if img is None:
            self.request(path)
        else:
            self._images.move_to_end(path)
        return img

    def request(self, path: Path) -> None:
        if path in self._images or path in self._pending:
            return
        self._pending.add(path)
        self._pool.start(_Job(self, path))

    def invalidate(self, path: Path) -> None:
        img = self._images.pop(path, None)
        if img is not None:
            self._bytes -= img.sizeInBytes()

    def pending(self) -> int:
        return len(self._pending)

    def shutdown(self) -> None:
        self._pool.clear()
        self._pool.waitForDone(3000)

    def _on_loaded(self, path: Path, img: QImage, error: str) -> None:
        self._pending.discard(path)
        if error or img.isNull():
            self.failed.emit(path, error or "unbekannter Fehler")
            return
        self.invalidate(path)
        self._images[path] = img
        self._bytes += img.sizeInBytes()
        while self._bytes > self.max_bytes and len(self._images) > 1:
            _old, dropped = self._images.popitem(last=False)
            self._bytes -= dropped.sizeInBytes()
        self.ready.emit(path)
