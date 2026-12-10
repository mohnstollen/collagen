"""Small previews of a layout (suggestion list, calendar page bar, overview)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap, QPolygonF

from ..core.layout import POLAROID_SIDE, POLAROID_TOP, Layout
from ..core.project import Project
from ..core.render import Crop, crop_box
from ..core.shapes import rings_in_box
from .adjusted import adjusted


def background_color(prj: Project) -> QColor:
    bg = prj.style.background
    return QColor(bg.color if bg.kind in ("color", "gradient") else "#9aa0a6")


def layout_pixmap(prj: Project, lay: Layout, paths: list[Path], proxies, size: int, crop_for=None) -> QPixmap:
    """Paint ``lay`` (cells refer to ``paths`` by index) into a square pixmap.

    ``crop_for(path, aspect)`` returns the :class:`Crop` to show (hand-set or smart crop)."""
    cw, ch = prj.profile.canvas_width_mm, prj.profile.canvas_height_mm
    b = prj.profile.bleed_mm
    scale = size / max(cw, ch)
    pix = QPixmap(size, size)
    pix.fill(QColor(0, 0, 0, 0))
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    ox, oy = (size - cw * scale) / 2, (size - ch * scale) / 2
    page = QRectF(ox, oy, cw * scale, ch * scale)
    p.fillRect(page, background_color(prj))
    if not lay.cells:  # empty page: show its outline
        p.setPen(QPen(QColor(128, 128, 128, 160), 1, Qt.PenStyle.DashLine))
        p.drawRect(page.adjusted(0.5, 0.5, -0.5, -0.5))
    p.translate(ox + b * scale, oy + b * scale)
    p.scale(scale, scale)  # from here on: mm
    if lay.shape is not None and lay.shape_box is not None:
        clip = QPainterPath()
        clip.setFillRule(Qt.FillRule.OddEvenFill)
        for ring in rings_in_box(lay.shape, lay.shape_box):
            clip.addPolygon(QPolygonF([QPointF(float(x), float(y)) for x, y in ring]))
            clip.closeSubpath()
        p.setClipPath(clip)
    for cell in lay.cells:
        r = cell.rect
        p.save()
        p.translate(r.x + r.w / 2, r.y + r.h / 2)
        p.rotate(cell.angle)
        rect = QRectF(-r.w / 2, -r.h / 2, r.w, r.h)
        photo = rect
        if lay.frame == "polaroid":
            p.fillRect(rect, QColor("#fbfaf6"))
            side, top = r.w * POLAROID_SIDE, r.w * POLAROID_TOP
            photo = QRectF(rect.x() + side, rect.y() + top, r.w - 2 * side, r.w - 2 * side)
        path = paths[cell.photo]
        img = adjusted(proxies.get(path), prj.adjust_for(path))
        trim = prj.trims.get(path)
        if img is not None and trim is not None:  # trimmed: only the section
            x0, y0, x1, y1 = trim
            img = img.copy(round(x0 * img.width()), round(y0 * img.height()),
                           max(1, round((x1 - x0) * img.width())), max(1, round((y1 - y0) * img.height())))
        if img is not None:
            crop = crop_for(path, photo.width() / photo.height()) if crop_for else Crop()
            z = max(1.0, crop.zoom)
            tw, th = max(1, round(photo.width() * scale * z)), max(1, round(photo.height() * scale * z))
            scaled = img.scaled(tw, th, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                Qt.TransformationMode.SmoothTransformation)
            x0, y0, x1, y1 = crop_box(scaled.width(), scaled.height(), photo.width() / photo.height(),
                                      Crop(z, crop.cx, crop.cy))
            p.drawImage(photo, scaled, QRectF(x0, y0, x1 - x0, y1 - y0))
        else:
            p.fillRect(photo, QColor("#aaaaaa"))
        if lay.frame == "polaroid" or lay.kind == "scatter":
            p.setPen(QPen(QColor(0, 0, 0, 70), 0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(rect)
        p.restore()
    p.end()
    return pix


def crop_source(prj: Project, infos: dict, faces: dict):
    """``crop_for`` for :func:`layout_pixmap`: the crops the canvas would show."""
    return lambda path, aspect: prj.crop_for(path, aspect, infos.get(path), faces.get(path))


def page_pixmap(prj: Project, proxies, size: int, infos: dict | None = None, faces: dict | None = None) -> QPixmap:
    """Preview of a project's current collage."""
    lay = Layout("custom", [], frame=prj.frame, shape=prj.shape, shape_box=prj.shape_box)
    from ..core.layout import Cell

    lay.cells = [Cell(c.rect, i, c.angle) for i, c in enumerate(prj.cells)]
    paths = [c.path for c in prj.cells]
    return layout_pixmap(prj, lay, paths, proxies, size, crop_source(prj, infos or {}, faces or {}))
