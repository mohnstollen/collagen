"""Photo discovery, metadata and colour-managed loading."""

from __future__ import annotations

import io
import os
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageCms, ImageOps

try:  # HEIC/HEIF support (iPhone)
    import pillow_heif

    pillow_heif.register_heif_opener()
    HEIF_SUPPORTED = True
except ImportError:  # pragma: no cover - optional at runtime
    HEIF_SUPPORTED = False

Image.MAX_IMAGE_PIXELS = 400_000_000  # large panoramas are legitimate input

SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".heic", ".heif"}

EXIF_ORIENTATION = 0x0112
EXIF_IFD = 0x8769
EXIF_DATETIME_ORIGINAL = 0x9003
EXIF_DATETIME = 0x0132

SRGB_PROFILE = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB"))
SRGB_ICC_BYTES = SRGB_PROFILE.tobytes()

# Linear Display P3 (D65) -> linear sRGB (D65)
_P3_TO_SRGB = np.array(
    [
        [1.2249401, -0.2249404, 0.0],
        [-0.0420569, 1.0420571, 0.0],
        [-0.0196376, -0.0786361, 1.0982735],
    ],
    dtype=np.float32,
)


@dataclass
class PhotoInfo:
    """Metadata of a photo, sizes already corrected for EXIF orientation."""

    path: Path
    width: int
    height: int
    taken: datetime | None
    mtime: float
    filesize: int
    trim: tuple[float, float, float, float] | None = None  # trimmed: (x0, y0, x1, y1) of the photo, 0..1
    full: tuple[int, int] | None = None  # trimmed: size of the whole photo (width, height are the section's)

    def trimmed(self, trim: tuple[float, float, float, float] | None) -> "PhotoInfo":
        """The info of a section of this photo: width and height are the section's,
        so layout, crops and resolution treat it like a photo of its own."""
        if trim is None or self.trim is not None:
            return self
        x0, y0, x1, y1 = trim
        return replace(self, width=max(1, round(self.width * (x1 - x0))), height=max(1, round(self.height * (y1 - y0))),
                       trim=tuple(trim), full=(self.width, self.height))

    def source_box(self, box: tuple[float, float, float, float], img_w: float, img_h: float) -> tuple[float, float, float, float]:
        """``box`` in this info's pixels (of the section, if trimmed) → the same box in
        an image of the whole photo that was loaded at ``img_w`` × ``img_h``."""
        x0, y0, x1, y1 = box
        if self.trim is None:
            k = img_w / self.width
            return x0 * k, y0 * k, x1 * k, y1 * k
        fw, fh = self.full
        ox, oy = self.trim[0] * fw, self.trim[1] * fh
        kx, ky = img_w / fw, img_h / fh
        return (x0 + ox) * kx, (y0 + oy) * ky, (x1 + ox) * kx, (y1 + oy) * ky

    @property
    def aspect(self) -> float:
        return self.width / self.height

    @property
    def megapixels(self) -> float:
        return self.width * self.height / 1e6

    @property
    def sort_date(self) -> datetime:
        return self.taken or datetime.fromtimestamp(self.mtime)


def is_supported(path: Path) -> bool:
    return path.suffix.lower() in SUPPORTED_EXTENSIONS and not path.name.startswith(".")


def scan_folder(folder: Path, recursive: bool = False) -> list[Path]:
    """Return supported image files in a folder, sorted by name."""
    folder = Path(folder)
    it = folder.rglob("*") if recursive else folder.iterdir()
    files = [p for p in it if p.is_file() and is_supported(p)]
    if recursive:
        files = [p for p in files if not any(part.startswith(".") for part in p.relative_to(folder).parts)]
    return sorted(files, key=lambda p: str(p).lower())


def expand_paths(paths: list[Path], recursive: bool = True) -> list[Path]:
    """Expand a mix of files and folders into a list of supported image files."""
    result: list[Path] = []
    seen: set[Path] = set()
    for p in paths:
        p = Path(p)
        candidates = scan_folder(p, recursive) if p.is_dir() else ([p] if p.is_file() and is_supported(p) else [])
        for c in candidates:
            r = c.resolve()
            if r not in seen:
                seen.add(r)
                result.append(c)
    return result


def _parse_exif_date(value) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.strptime(str(value).strip()[:19], "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None


def read_info(path: Path) -> PhotoInfo:
    """Read size, orientation and capture date without decoding pixels."""
    path = Path(path)
    st = path.stat()
    with Image.open(path) as im:
        w, h = im.size
        exif = im.getexif()
        orientation = exif.get(EXIF_ORIENTATION, 1)
        if orientation in (5, 6, 7, 8):
            w, h = h, w
        taken = _parse_exif_date(exif.get_ifd(EXIF_IFD).get(EXIF_DATETIME_ORIGINAL)) or _parse_exif_date(
            exif.get(EXIF_DATETIME)
        )
    return PhotoInfo(path=path, width=w, height=h, taken=taken, mtime=st.st_mtime, filesize=st.st_size)


def sort_photos(photos: list[PhotoInfo], order: str = "date") -> list[PhotoInfo]:
    """Order by ``"date"`` (capture date), ``"name"`` or ``"mtime"`` (copy order)."""
    if order == "name":
        return sorted(photos, key=lambda p: p.path.name.lower())
    if order == "mtime":
        return sorted(photos, key=lambda p: (p.mtime, p.path.name.lower()))
    return sorted(photos, key=lambda p: (p.sort_date, p.path.name.lower()))


def _srgb_encode(lin: np.ndarray) -> np.ndarray:
    lin = np.clip(lin, 0.0, 1.0)
    return np.where(lin <= 0.0031308, lin * 12.92, 1.055 * np.power(lin, 1 / 2.4) - 0.055)


def _srgb_decode(enc: np.ndarray) -> np.ndarray:
    return np.where(enc <= 0.04045, enc / 12.92, np.power((enc + 0.055) / 1.055, 2.4))


def display_p3_to_srgb(img: Image.Image) -> Image.Image:
    """Convert an RGB image in Display P3 to sRGB (used for HEIC without ICC)."""
    arr = np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0
    lin = _srgb_decode(arr) @ _P3_TO_SRGB.T
    out = (_srgb_encode(lin) * 255.0 + 0.5).astype(np.uint8)
    return Image.fromarray(out, "RGB")


def _is_srgb_profile(profile: ImageCms.ImageCmsProfile) -> bool:
    try:
        desc = ImageCms.getProfileDescription(profile) or ""
    except ImageCms.PyCMSError:
        return False
    return desc.strip().lower().startswith("srgb")


def to_srgb(img: Image.Image) -> Image.Image:
    """Return an RGB (or RGBA) image in sRGB, honouring an embedded colour profile."""
    icc = img.info.get("icc_profile")
    nclx = img.info.get("nclx_profile")

    alpha = None
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        img = img.convert("RGBA")
        alpha = img.getchannel("A")
        img = img.convert("RGB")
    elif img.mode not in ("RGB", "L", "CMYK"):
        img = img.convert("RGB")

    converted = None
    if icc:
        try:
            src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
            if not (_is_srgb_profile(src) and img.mode == "RGB"):
                converted = ImageCms.profileToProfile(
                    img, src, SRGB_PROFILE, renderingIntent=ImageCms.Intent.PERCEPTUAL, outputMode="RGB"
                )
        except (ImageCms.PyCMSError, OSError, ValueError):
            converted = None
    elif isinstance(nclx, dict) and nclx.get("color_primaries") == 12:  # Display P3
        converted = display_p3_to_srgb(img)

    if converted is None:
        converted = img.convert("RGB")
    if alpha is not None:
        converted = converted.convert("RGBA")
        converted.putalpha(alpha)
    return converted


def load_image(path: Path, min_scale: float = 1.0) -> tuple[Image.Image, float]:
    """Load a photo upright and in sRGB.

    ``min_scale`` is the smallest scale (relative to the oriented original) the
    caller needs; JPEGs are then decoded at a reduced size where possible.
    Returns the image and the scale actually used (image width / original width).
    """
    with Image.open(path) as im:
        orig_w, orig_h = im.size
        orientation = im.getexif().get(EXIF_ORIENTATION, 1)
        if im.format == "JPEG" and min_scale < 0.5:
            im.draft("RGB", (max(1, int(orig_w * min_scale) + 1), max(1, int(orig_h * min_scale) + 1)))
        im.load()
        img = ImageOps.exif_transpose(im) if orientation != 1 else im.copy()
        img.info = dict(im.info)
    oriented_w = orig_h if orientation in (5, 6, 7, 8) else orig_w
    img = to_srgb(img)
    return img, img.width / oriented_w


def load_proxy(path: Path, max_side: int) -> Image.Image:
    """Load a small upright sRGB preview with the longest side at most ``max_side``."""
    info = read_info(path)
    scale = min(1.0, max_side / max(info.width, info.height))
    img, _ = load_image(path, min_scale=scale)
    img.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    return img


def file_key(path: Path) -> str:
    """A cache key that changes when the file changes."""
    st = os.stat(path)
    return f"{Path(path).resolve()}|{st.st_mtime_ns}|{st.st_size}"
