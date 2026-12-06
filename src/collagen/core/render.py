"""Rendering a collage to an image and exporting it for print."""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .adjust import Adjust, apply_adjust
from .deco import DECO_PAD_MM, Pin, Tape, deco_for, tape_polygon
from .layout import CAPTION_EM, CAPTION_INK, Layout, Rect, Thresholds, caption_area, cell_dpi, photo_area, visible_pixels
from .shapes import rasterize, rings_in_box
from .photos import SRGB_ICC_BYTES, PhotoInfo, load_image
from .profiles import Profile
from .units import mm_to_px_f


@dataclass
class Crop:
    """Visible section of a photo inside its cell.

    ``zoom`` >= 1 magnifies relative to "cover" fit; ``cx``/``cy`` is the centre of
    the visible section in relative photo coordinates (0..1).
    """

    zoom: float = 1.0
    cx: float = 0.5
    cy: float = 0.5


@dataclass
class Background:
    kind: str = "color"  # color | gradient | image | blur
    color: str = "#ffffff"
    color2: str = "#dddddd"
    angle: float = 90.0  # gradient direction in degrees, 90 = top to bottom
    image: str | None = None  # path for kind == "image"
    blur_photo: int = 0  # photo index for kind == "blur"
    blur_radius_mm: float = 8.0


@dataclass
class Style:
    gap_mm: float = 3.0
    margin_mm: float = 0.0
    border_mm: float = 0.0
    border_color: str = "#ffffff"
    radius_mm: float = 0.0
    shadow: bool = False
    smart_crop: bool = True  # keep detected faces in the picture
    deco: str = "none"  # none | tape | pin | mixed (not in shape collages)
    adjust: Adjust = field(default_factory=Adjust)  # uniform filter/correction for all photos
    background: Background = field(default_factory=Background)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Style":
        bg = Background(**d.get("background", {}))
        adj = Adjust.from_dict(d.get("adjust"))
        known = set(cls.__dataclass_fields__)
        fields = {k: v for k, v in d.items() if k not in ("background", "adjust") and k in known}
        return cls(background=bg, adjust=adj, **fields)


def content_area(profile: Profile, style: Style) -> Rect:
    """The area the layout fills, in mm (trim coordinates).

    Without an outer margin the photos run into the bleed; with a margin they are
    inset from the trim edge.
    """
    if style.margin_mm <= 0:
        b = profile.bleed_mm
        return Rect(-b, -b, profile.canvas_width_mm, profile.canvas_height_mm)
    m = style.margin_mm
    return Rect(m, m, profile.width_mm - 2 * m, profile.height_mm - 2 * m)


def crop_box(pw: float, ph: float, cell_aspect: float, crop: Crop) -> tuple[float, float, float, float]:
    """Visible box (x0, y0, x1, y1) in photo pixel coordinates."""
    vw, vh = visible_pixels(pw, ph, cell_aspect)
    zoom = max(1.0, crop.zoom)
    vw, vh = vw / zoom, vh / zoom
    x0 = min(max(crop.cx * pw - vw / 2, 0.0), pw - vw)
    y0 = min(max(crop.cy * ph - vh / 2, 0.0), ph - vh)
    return x0, y0, x0 + vw, y0 + vh


def clamp_crop(pw: float, ph: float, cell_aspect: float, crop: Crop) -> Crop:
    """Return a crop whose centre keeps the visible box inside the photo."""
    x0, y0, x1, y1 = crop_box(pw, ph, cell_aspect, crop)
    return Crop(max(1.0, crop.zoom), (x0 + x1) / 2 / pw, (y0 + y1) / 2 / ph)


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    v = value.strip().lstrip("#")
    if len(v) == 3:
        v = "".join(ch * 2 for ch in v)
    return int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)


class PxMapper:
    """Maps mm (trim coordinates) to canvas pixels."""

    def __init__(self, profile: Profile, scale: float = 1.0):
        self.dpi = profile.dpi * scale
        self.bleed = profile.bleed_mm
        full_w, full_h = profile.size_px
        self.size = (max(1, round(full_w * scale)), max(1, round(full_h * scale)))

    def x(self, mm: float) -> int:
        return round(mm_to_px_f(mm + self.bleed, self.dpi))

    def y(self, mm: float) -> int:
        return round(mm_to_px_f(mm + self.bleed, self.dpi))

    def rect(self, r: Rect) -> tuple[int, int, int, int]:
        return self.x(r.x), self.y(r.y), self.x(r.x + r.w), self.y(r.y + r.h)

    def length(self, mm: float) -> float:
        return mm_to_px_f(mm, self.dpi)


def _gradient(size: tuple[int, int], c1: str, c2: str, angle: float) -> Image.Image:
    w, h = size
    a = np.deg2rad(angle)
    dx, dy = np.cos(a), np.sin(a)
    xs = np.linspace(-0.5, 0.5, w, dtype=np.float32)
    ys = np.linspace(-0.5, 0.5, h, dtype=np.float32)
    t = xs[None, :] * dx + ys[:, None] * dy
    span = abs(dx) * 0.5 + abs(dy) * 0.5
    t = (t + span) / (2 * span) if span > 0 else np.zeros_like(t)
    a1 = np.array(hex_to_rgb(c1), dtype=np.float32)
    a2 = np.array(hex_to_rgb(c2), dtype=np.float32)
    arr = a1[None, None, :] * (1 - t[..., None]) + a2[None, None, :] * t[..., None]
    return Image.fromarray(np.clip(arr + 0.5, 0, 255).astype(np.uint8), "RGB")


def _cover(img: Image.Image, size: tuple[int, int]) -> Image.Image:
    w, h = size
    x0, y0, x1, y1 = crop_box(img.width, img.height, w / h, Crop())
    return img.resize((w, h), Image.Resampling.LANCZOS, box=(x0, y0, x1, y1))


def render_background(
    size: tuple[int, int], bg: Background, photos: list[PhotoInfo], px_per_mm: float, proxy_loader=None
) -> Image.Image:
    if bg.kind == "gradient":
        return _gradient(size, bg.color, bg.color2, bg.angle)
    if bg.kind in ("image", "blur"):
        src = None
        try:
            if bg.kind == "image" and bg.image:
                src, _ = load_image(Path(bg.image), min_scale=0.25)
            elif bg.kind == "blur" and photos:
                info = photos[min(max(bg.blur_photo, 0), len(photos) - 1)]
                src = proxy_loader(info) if proxy_loader else load_image(info.path, min_scale=0.125)[0]
        except OSError:
            src = None
        if src is not None:
            src = src.convert("RGB")
            if bg.kind == "blur":
                small = (max(1, size[0] // 8), max(1, size[1] // 8))
                img = _cover(src, small)
                img = img.filter(ImageFilter.GaussianBlur(max(1.0, bg.blur_radius_mm * px_per_mm / 8)))
                return img.resize(size, Image.Resampling.BICUBIC)
            return _cover(src, size)
    return Image.new("RGB", size, hex_to_rgb(bg.color))


def _rounded_mask(size: tuple[int, int], radius: float) -> Image.Image:
    w, h = size
    ss = 2
    mask = Image.new("L", (w * ss, h * ss), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w * ss - 1, h * ss - 1), radius=radius * ss, fill=255)
    return mask.resize(size, Image.Resampling.LANCZOS)


ImageSource = Callable[[PhotoInfo, float], tuple[Image.Image, float]]


def _default_source(info: PhotoInfo, min_scale: float) -> tuple[Image.Image, float]:
    return load_image(info.path, min_scale=min_scale)


POLAROID_COLOR = "#fbfaf6"
SHADOW_OFFSET_MM = (0.7, 1.1)
SHADOW_BLUR_MM = 1.6
SHADOW_OPACITY = 0.38


def _composite(layer: Image.Image, img: Image.Image, x: int, y: int) -> None:
    """Alpha-composite ``img`` (RGBA) onto ``layer`` at (x, y), clipping at the edges."""
    lw, lh = layer.size
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(lw, x + img.width), min(lh, y + img.height)
    if x1 <= x0 or y1 <= y0:
        return
    part = img.crop((x0 - x, y0 - y, x1 - x, y1 - y))
    layer.alpha_composite(part, (x0, y0))


def _shadow(alpha: Image.Image, blur_px: float) -> tuple[Image.Image, int]:
    """Soft shadow (RGBA, black) from an alpha mask; returns the image and its padding."""
    pad = int(blur_px * 2.5) + 2
    a = Image.new("L", (alpha.width + 2 * pad, alpha.height + 2 * pad), 0)
    a.paste(alpha, (pad, pad))
    k = 4
    small = a.resize((max(1, a.width // k), max(1, a.height // k)), Image.Resampling.BILINEAR)
    small = small.filter(ImageFilter.GaussianBlur(max(0.5, blur_px / k)))
    a = small.resize(a.size, Image.Resampling.BILINEAR).point(lambda v: int(v * SHADOW_OPACITY))
    sh = Image.new("RGBA", a.size, (0, 0, 0, 0))
    sh.putalpha(a)
    return sh, pad


def render(
    profile: Profile,
    layout: Layout,
    photos: list[PhotoInfo],
    crops: dict[int, Crop] | None = None,
    style: Style | None = None,
    scale: float = 1.0,
    source: ImageSource | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> Image.Image:
    """Render the collage. ``scale`` < 1 gives a smaller preview.

    ``crops`` maps the cell index to its crop; ``source`` loads a photo at a given
    minimum scale (defaults to loading the original). Cells are drawn in list
    order, later ones on top.
    """
    style = style or Style()
    crops = crops or {}
    source = source or _default_source
    pm = PxMapper(profile, scale)
    px_per_mm = pm.length(1.0)
    canvas = render_background(pm.size, style.background, photos, px_per_mm).convert("RGBA")
    layer = Image.new("RGBA", pm.size, (0, 0, 0, 0))
    polaroid = layout.frame == "polaroid"

    total = len(layout.cells)
    for idx, cell in enumerate(layout.cells):
        info = photos[cell.photo]
        x0, y0, x1, y1 = pm.rect(cell.rect)
        cw, ch = x1 - x0, y1 - y0
        if cw <= 0 or ch <= 0:
            continue
        pa = photo_area(cell.rect, style.border_mm, layout.frame)
        px0, py0, px1, py1 = pm.rect(pa)
        iw, ih = px1 - px0, py1 - py0
        if iw <= 0 or ih <= 0:
            continue
        ox, oy = px0 - x0, py0 - y0

        crop = crops.get(idx, Crop())
        bx0, by0, bx1, by1 = crop_box(info.width, info.height, iw / ih, crop)
        needed = iw / max(bx1 - bx0, 1e-6)
        img, _ = source(info, min(1.0, needed))
        k = img.width / info.width  # actual scale of the loaded image
        box = (bx0 * k, by0 * k, bx1 * k, by1 * k)
        photo = img.convert("RGB").resize((iw, ih), Image.Resampling.LANCZOS, box=box, reducing_gap=3.0)
        del img
        photo = apply_adjust(photo, cell.adjust if cell.adjust is not None else style.adjust)

        radius = 0.0 if polaroid else pm.length(style.radius_mm)
        if polaroid:
            tile = Image.new("RGB", (cw, ch), hex_to_rgb(POLAROID_COLOR))
            tile.paste(photo, (ox, oy))
            if cell.caption.strip():
                cap = caption_area(cell.rect)
                draw_caption(tile, cell.caption.strip(), (
                    pm.length(cap.x - cell.rect.x), pm.length(cap.y - cell.rect.y), pm.length(cap.w), pm.length(cap.h)))
        elif style.border_mm > 0:
            border = pm.length(style.border_mm)
            tile = Image.new("RGB", (cw, ch), hex_to_rgb(style.border_color))
            inner_mask = _rounded_mask((iw, ih), max(0.0, radius - border)) if radius > border else None
            tile.paste(photo, (ox, oy), inner_mask)
        else:
            tile = photo if (iw, ih) == (cw, ch) else photo.resize((cw, ch))
        alpha = _rounded_mask((cw, ch), radius) if radius > 0.5 else Image.new("L", (cw, ch), 255)
        rgba = tile.convert("RGBA")
        rgba.putalpha(alpha)
        if abs(cell.angle) > 0.01:
            rgba = rgba.rotate(-cell.angle, resample=Image.Resampling.BICUBIC, expand=True)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        dx, dy = round(cx - rgba.width / 2), round(cy - rgba.height / 2)
        if style.shadow:
            sh, pad = _shadow(rgba.getchannel("A"), pm.length(SHADOW_BLUR_MM))
            _composite(
                layer, sh, dx - pad + round(pm.length(SHADOW_OFFSET_MM[0])), dy - pad + round(pm.length(SHADOW_OFFSET_MM[1]))
            )
        _composite(layer, rgba, dx, dy)
        if style.deco != "none" and layout.shape is None:
            items = deco_for(cell.rect.w, cell.rect.h, style.deco, info.path.name, idx)
            if items:
                deco = draw_deco(items, cw, ch, px_per_mm)
                if abs(cell.angle) > 0.01:
                    deco = deco.rotate(-cell.angle, resample=Image.Resampling.BICUBIC, expand=True)
                _composite(layer, deco, round(cx - deco.width / 2), round(cy - deco.height / 2))
        if progress:
            progress(idx + 1, total)

    if layout.shape is not None and layout.shape_box is not None:
        rings = rings_in_box(layout.shape, layout.shape_box)
        b = profile.bleed_mm
        cov = rasterize(rings, pm.size, origin=(-b, -b), scale=px_per_mm, supersample=2)
        mask = Image.fromarray((cov * 255 + 0.5).astype(np.uint8), "L")
        a = np.asarray(layer.getchannel("A"), dtype=np.uint16) * np.asarray(mask, dtype=np.uint16) // 255
        layer.putalpha(Image.fromarray(a.astype(np.uint8), "L"))
    canvas.alpha_composite(layer)
    return canvas.convert("RGB")


def draw_deco(items: list, cw: int, ch: int, px_per_mm: float) -> Image.Image:
    """Tape and pins of one cell as an RGBA image centred on the cell
    (``cw`` × ``ch`` px plus a margin for parts that stick out)."""
    pad = round(DECO_PAD_MM * px_per_mm)
    size = (cw + 2 * pad, ch + 2 * pad)
    k = px_per_mm

    def pt(x, y):
        return (pad + x * k, pad + y * k)

    shadow = Image.new("L", size, 0)
    sd = ImageDraw.Draw(shadow)
    top = Image.new("RGBA", size, (0, 0, 0, 0))
    td = ImageDraw.Draw(top)
    for it in items:
        if isinstance(it, Tape):
            poly = tape_polygon(it)
            sd.polygon([pt(x + 0.25, y + 0.45) for x, y in poly], fill=70)
            td.polygon([pt(x, y) for x, y in poly], fill=it.color)
        elif isinstance(it, Pin):
            r = it.r
            sd.ellipse([pt(it.cx - r + 0.9, it.cy - r + 1.4), pt(it.cx + r + 0.9, it.cy + r + 1.4)], fill=120)
            base = hex_to_rgb(it.color)
            dark = tuple(max(0, int(c * 0.62)) for c in base)
            td.ellipse([pt(it.cx - r, it.cy - r), pt(it.cx + r, it.cy + r)], fill=dark + (255,))
            r2 = r * 0.86
            td.ellipse([pt(it.cx - r2 - r * 0.06, it.cy - r2 - r * 0.08), pt(it.cx + r2 - r * 0.06, it.cy + r2 - r * 0.08)],
                       fill=base + (255,))
            h = r * 0.32
            hx, hy = it.cx - r * 0.33, it.cy - r * 0.36
            td.ellipse([pt(hx - h, hy - h), pt(hx + h, hy + h)], fill=(255, 255, 255, 170))
    shadow = shadow.filter(ImageFilter.GaussianBlur(max(0.5, 0.6 * k)))
    out = Image.new("RGBA", size, (0, 0, 0, 0))
    out.putalpha(shadow)
    out.alpha_composite(top)
    return out


@dataclass
class PhotoReport:
    path: Path
    dpi: float
    status: str


@dataclass
class ExportReport:
    path: Path
    width_px: int
    height_px: int
    dpi: int
    width_mm: float
    height_mm: float
    file_size: int
    photos: list[PhotoReport]
    quality: int | None = None  # JPEG quality actually used
    note: str = ""

    @property
    def worst(self) -> PhotoReport | None:
        return min(self.photos, key=lambda p: p.dpi) if self.photos else None

    def text(self) -> str:
        lines = [
            f"Datei:      {self.path}",
            f"Größe:      {self.width_px} × {self.height_px} px  ({self.width_mm:.2f} × {self.height_mm:.2f} mm bei {self.dpi} dpi)",
            f"Dateigröße: {self.file_size / 1e6:.1f} MB" + (f"  (JPEG-Qualität {self.quality})" if self.quality else ""),
        ]
        if self.note:
            lines.append(self.note)
        w = self.worst
        if w:
            label = {"green": "grün", "yellow": "gelb", "red": "rot"}[w.status]
            lines.append(f"Schlechtestes Foto: {w.path.name} – {w.dpi:.0f} dpi ({label})")
        return "\n".join(lines)


def photo_reports(
    layout: Layout, photos: list[PhotoInfo], crops: dict[int, Crop], style: Style, th: Thresholds
) -> list[PhotoReport]:
    out = []
    for idx, cell in enumerate(layout.cells):
        info = photos[cell.photo]
        crop = crops.get(idx, Crop())
        dpi = cell_dpi(info.width, info.height, cell.rect, style.border_mm, crop.zoom, frame=layout.frame)
        out.append(PhotoReport(info.path, dpi, th.status(dpi)))
    return out


MIN_JPEG_QUALITY = 70
CAPTION_FONT = Path(__file__).resolve().parents[1] / "data" / "Caveat.ttf"


def caption_font(size_px: float):
    from PIL import ImageFont

    try:
        return ImageFont.truetype(str(CAPTION_FONT), max(1, round(size_px)))
    except OSError:  # font missing: Pillow's built-in scalable font
        return ImageFont.load_default(max(1, round(size_px)))


def caption_size(text: str, box_w: float, box_h: float, measure) -> float:
    """Font size (em) for a caption: ``CAPTION_EM`` of the strip, smaller if the
    text is too wide. ``measure(size)`` returns the text width at that size."""
    size = CAPTION_EM * box_h
    while size > 1 and measure(size) > 0.94 * box_w:
        size *= 0.92
    return size


def draw_caption(tile: Image.Image, text: str, box: tuple[float, float, float, float]) -> None:
    """Write ``text`` centred into ``box`` (x, y, w, h in tile pixels)."""
    from PIL import ImageDraw

    x, y, w, h = box
    if w <= 2 or h <= 2:
        return
    size = caption_size(text, w, h, lambda s: caption_font(s).getlength(text))
    draw = ImageDraw.Draw(tile)
    draw.text((x + w / 2, y + h / 2), text, font=caption_font(size), fill=hex_to_rgb(CAPTION_INK), anchor="mm")


def save_image(img: Image.Image, path: Path, dpi: int, fmt: str | None = None, quality: int = 95) -> None:
    """Save in sRGB with embedded ICC profile and dpi metadata (atomic write)."""
    path = Path(path)
    fmt = (fmt or path.suffix.lstrip(".")).upper()
    if fmt == "JPG":
        fmt = "JPEG"
    tmp = path.with_name(f".{path.name}.tmp")
    if fmt == "JPEG":
        img.convert("RGB").save(
            tmp, "JPEG", quality=quality, subsampling=0, optimize=True, dpi=(dpi, dpi), icc_profile=SRGB_ICC_BYTES
        )
    elif fmt == "PNG":
        img.convert("RGB").save(tmp, "PNG", dpi=(dpi, dpi), icc_profile=SRGB_ICC_BYTES, optimize=False)
    else:
        raise ValueError(f"Nicht unterstütztes Format: {fmt}")
    os.replace(tmp, path)


def export(
    path: Path,
    profile: Profile,
    layout: Layout,
    photos: list[PhotoInfo],
    crops: dict[int, Crop] | None = None,
    style: Style | None = None,
    quality: int = 95,
    thresholds: Thresholds | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> ExportReport:
    style = style or Style()
    crops = crops or {}
    img = render(profile, layout, photos, crops, style, progress=progress)
    path = Path(path)
    is_jpeg = path.suffix.lower() in (".jpg", ".jpeg")
    save_image(img, path, profile.dpi, quality=quality)
    note = ""
    limit = profile.max_file_mb
    if limit and path.stat().st_size > limit * 1e6:
        if is_jpeg:
            q = quality
            while path.stat().st_size > limit * 1e6 and q > MIN_JPEG_QUALITY:
                q = max(MIN_JPEG_QUALITY, q - 5)
                save_image(img, path, profile.dpi, quality=q)
            if path.stat().st_size > limit * 1e6:
                note = f"Achtung: Auch mit JPEG-Qualität {q} größer als die erlaubten {limit:g} MB."
            else:
                note = f"Qualität auf {q} gesenkt, damit die Datei unter {limit:g} MB bleibt."
            quality = q
        else:
            note = f"Achtung: Die PNG-Datei ist größer als die erlaubten {limit:g} MB – besser als JPEG exportieren."
    reports = photo_reports(layout, photos, crops, style, thresholds or Thresholds())
    return ExportReport(
        path=Path(path),
        width_px=img.width,
        height_px=img.height,
        dpi=profile.dpi,
        width_mm=profile.canvas_width_mm,
        height_mm=profile.canvas_height_mm,
        file_size=path.stat().st_size,
        photos=reports,
        quality=quality if is_jpeg else None,
        note=note,
    )


# ---------------------------------------------------------------- test print
A4_MM = (210.0, 297.0)
PROOF_MARGIN_MM = 12.0
PROOF_LABEL_MM = 16.0


def proof_region(profile: Profile, center: tuple[float, float], paper: tuple[float, float] = A4_MM) -> Rect:
    """The part of the page (trim coordinates, mm) that fits on the paper at
    100 %, centred on ``center`` as far as the page allows."""
    aw = paper[0] - 2 * PROOF_MARGIN_MM
    ah = paper[1] - 2 * PROOF_MARGIN_MM - PROOF_LABEL_MM
    w, h = min(aw, profile.width_mm), min(ah, profile.height_mm)
    x = min(max(center[0] - w / 2, 0.0), profile.width_mm - w)
    y = min(max(center[1] - h / 2, 0.0), profile.height_mm - h)
    return Rect(x, y, w, h)


def proof_sheet(
    path: Path,
    profile: Profile,
    layout: Layout,
    photos: list[PhotoInfo],
    crops: dict[int, Crop] | None = None,
    style: Style | None = None,
    center: tuple[float, float] | None = None,
    paper: tuple[float, float] = A4_MM,
    progress: Callable[[int, int], None] | None = None,
) -> Rect:
    """Write a PDF test print: a region of the collage at original size on A4,
    with a 50 mm scale bar to check that the printer did not scale it.

    Returns the region (mm) that is on the sheet.
    """
    from PIL import ImageFont

    from .shapes import find_font

    if center is None:
        center = (profile.width_mm / 2, profile.height_mm / 2)
    region = proof_region(profile, center, paper)
    img = render(profile, layout, photos, crops, style, progress=progress)
    pm = PxMapper(profile)
    part = img.crop(pm.rect(region))
    del img
    dpi = profile.dpi
    k = pm.length(1.0)
    sheet = Image.new("RGB", (round(paper[0] * k), round(paper[1] * k)), "white")
    ox, oy = round(PROOF_MARGIN_MM * k), round(PROOF_MARGIN_MM * k)
    sheet.paste(part, (ox, oy))
    d = ImageDraw.Draw(sheet)
    d.rectangle([ox - 1, oy - 1, ox + part.width, oy + part.height], outline=(150, 150, 150), width=max(1, round(0.15 * k)))
    font_path = find_font()
    size = round(2.6 * k)
    font = ImageFont.truetype(font_path, size) if font_path else ImageFont.load_default(size)
    small = ImageFont.truetype(font_path, round(2.1 * k)) if font_path else ImageFont.load_default(round(2.1 * k))
    ty = oy + part.height + round(3 * k)
    # scale bar: exactly 50 mm
    bar = round(50 * k)
    d.rectangle([ox, ty, ox + bar, ty + round(1.2 * k)], fill=(30, 30, 30))
    for mm in range(0, 51, 10):
        x = ox + round(mm * k)
        d.line([x, ty - round(1.2 * k), x, ty + round(1.2 * k)], fill=(30, 30, 30), width=max(1, round(0.2 * k)))
    d.text((ox + bar + round(3 * k), ty - round(0.8 * k)), "50 mm – bitte nachmessen", font=font, fill=(30, 30, 30))
    d.text(
        (ox, ty + round(4 * k)),
        f"Druckprobe in Originalgröße · Ausschnitt {region.x:.0f}–{region.x + region.w:.0f} × "
        f"{region.y:.0f}–{region.y + region.h:.0f} mm von {profile.width_mm:g} × {profile.height_mm:g} mm",
        font=small, fill=(90, 90, 90),
    )
    d.text(
        (ox, ty + round(7.5 * k)),
        "Beim Drucken „Tatsächliche Größe“ bzw. 100 % wählen, nicht „An Seite anpassen“.",
        font=small, fill=(90, 90, 90),
    )
    path = Path(path)
    sheet.save(path, "PDF", resolution=float(dpi))
    return region
