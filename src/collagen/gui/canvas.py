"""The collage canvas: live preview built from proxies, with guides and interaction.

Scene units are millimetres in trim coordinates (origin = top-left trim corner).
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QByteArray, QLineF, QMimeData, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QDrag,
    QFont,
    QFontDatabase,
    QFontMetricsF,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QRadialGradient,
    QTransform,
)
from PySide6.QtWidgets import QGraphicsItem, QGraphicsScene, QGraphicsView, QMenu

from ..core.layout import CAPTION_INK, Rect, caption_area, cell_dpi, photo_area, visible_pixels
from ..core.photos import is_supported
from ..core.render import (
    CAPTION_FONT,
    POLAROID_COLOR,
    SHADOW_OFFSET_MM,
    Crop,
    caption_size,
    clamp_crop,
    crop_box,
    render_background,
)
from ..core.deco import DECO_PAD_MM, Pin, Tape, deco_for, tape_polygon
from ..core.shapes import rings_in_box
from .adjusted import adjusted
from .proxies import build_proxy, pil_to_qimage

if TYPE_CHECKING:
    from ..core.photos import PhotoInfo
    from ..core.project import Project
    from .proxies import ProxyCache

MIME_CELL = "application/x-collagen-cell"
MIME_PHOTO = "application/x-collagen-photo"

_caption_family: str | None = None


def caption_qfont() -> QFont:
    """The handwriting font used for polaroid captions (also in the export)."""
    global _caption_family
    if _caption_family is None:
        fid = QFontDatabase.addApplicationFont(str(CAPTION_FONT))
        families = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
        _caption_family = families[0] if families else ""
    f = QFont(_caption_family) if _caption_family else QFont()
    f.setPixelSize(100)
    return f


def paint_caption(painter: QPainter, text: str, area: QRectF) -> None:
    """Draw ``text`` centred into ``area`` (scene units), sized like the export."""
    font = caption_qfont()
    fm = QFontMetricsF(font)
    w100 = fm.horizontalAdvance(text)
    if w100 <= 0 or area.width() <= 0 or area.height() <= 0:
        return
    k = caption_size(text, area.width(), area.height(), lambda s: w100 * s / 100) / 100
    path = QPainterPath()
    path.addText(0, 0, font, text)
    painter.save()
    painter.translate(area.center().x() - w100 * k / 2, area.center().y() + (fm.ascent() - fm.descent()) / 2 * k)
    painter.scale(k, k)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.fillPath(path, QColor(CAPTION_INK))
    painter.restore()


STATUS_COLORS = {"green": QColor("#2e9d4f"), "yellow": QColor("#e5b700"), "red": QColor("#d93636")}
STATUS_LABELS = {"green": "grün", "yellow": "gelb", "red": "rot"}


def qrect(r: Rect) -> QRectF:
    return QRectF(r.x, r.y, r.w, r.h)


class BackgroundItem(QGraphicsItem):
    def __init__(self, view: "CanvasView"):
        super().__init__()
        self.view = view
        self._cache_key = None
        self._cache_img: QImage | None = None
        self.setZValue(-10)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    def boundingRect(self) -> QRectF:
        return self.view.canvas_rect()

    def paint(self, painter: QPainter, option, widget=None) -> None:
        prj = self.view.project
        if prj is None:
            return
        rect = self.boundingRect()
        bg = prj.style.background
        if bg.kind == "gradient":
            a = math.radians(bg.angle)
            c = rect.center()
            half = 0.5 * (abs(math.cos(a)) * rect.width() + abs(math.sin(a)) * rect.height())
            d = QPointF(math.cos(a) * half, math.sin(a) * half)
            g = QLinearGradient(c - d, c + d)
            g.setColorAt(0, QColor(bg.color))
            g.setColorAt(1, QColor(bg.color2))
            painter.fillRect(rect, QBrush(g))
        elif bg.kind in ("image", "blur"):
            img = self._background_image()
            if img is not None:
                painter.drawImage(rect, img)
            else:
                painter.fillRect(rect, QColor(bg.color))
        else:
            painter.fillRect(rect, QColor(bg.color))

    def _background_image(self) -> QImage | None:
        prj = self.view.project
        bg = prj.style.background
        photos = [self.view.infos[c.path] for c in prj.cells if c.path in self.view.infos]
        blur_path = photos[min(bg.blur_photo, len(photos) - 1)].path if photos and bg.kind == "blur" else None
        key = (bg.kind, bg.image, blur_path, bg.blur_radius_mm, prj.profile.canvas_width_mm, prj.profile.canvas_height_mm)
        if key != self._cache_key:
            self._cache_key = key
            rect = self.boundingRect()
            w = 600
            h = max(1, round(w * rect.height() / rect.width()))
            try:
                pil = render_background(
                    (w, h), bg, photos, w / rect.width(), proxy_loader=lambda info: build_proxy(info.path)
                )
                self._cache_img = pil_to_qimage(pil)
            except OSError:
                self._cache_img = None
        return self._cache_img


MIN_FREE_MM = 12.0  # smallest photo in free mode


class CellItem(QGraphicsItem):
    def __init__(self, view: "CanvasView", index: int):
        super().__init__()
        self.view = view
        self.index = index
        self._press: QPointF | None = None
        self._press_crop: Crop | None = None
        self._drag_mode = False
        self._hover = False
        self._free: dict | None = None  # free arrangement drag in progress
        self.setAcceptHoverEvents(True)
        self.setCursor(Qt.CursorShape.SizeAllCursor if view.freeform else Qt.CursorShape.OpenHandCursor)
        self.sync_transform()

    def sync_transform(self) -> None:
        """Rotation about the cell centre; list order is the stacking order."""
        if self.index >= len(self.view.project.cells):
            return
        self.prepareGeometryChange()
        self.setTransformOriginPoint(self.rect().center())
        self.setRotation(self.cell.angle)
        self.setZValue(self.index)

    # geometry ------------------------------------------------------
    @property
    def cell(self):
        return self.view.project.cells[self.index]

    @property
    def info(self) -> "PhotoInfo | None":
        """The photo as the collage sees it: the trimmed section, if it is trimmed."""
        info = self.view.infos.get(self.cell.path)
        return self.view.project.trimmed(info) if info is not None else None

    def rect(self) -> QRectF:
        return qrect(self.cell.rect)

    def inner(self) -> Rect:
        prj = self.view.project
        return photo_area(self.cell.rect, prj.style.border_mm, prj.frame)

    def crop(self) -> Crop:
        """Crop set by hand, else the smart crop around detected faces."""
        prj = self.view.project
        return prj.crop_for(self.cell.path, self.inner().aspect, self.view.infos.get(self.cell.path),
                            self.view.faces.get(self.cell.path))

    def boundingRect(self) -> QRectF:
        if self._deco_on() or self.view.freeform:
            p = DECO_PAD_MM
            return self.rect().adjusted(-p, -p, p, p)
        return self.rect().adjusted(-1, -1, 4, 4)  # room for the shadow

    # free arrangement ------------------------------------------------
    def _free_active(self) -> bool:
        return self.view.freeform and self.view.selected == self.index

    def free_handles(self) -> tuple[dict[str, QPointF], float]:
        """Handles of the selected cell in free mode (item coordinates) and their radius."""
        scale = self.view.transform().m11() or 1.0
        r = min(6.0 / scale, 4.0)
        rect = self.rect()
        up = min(26.0 / scale, DECO_PAD_MM - r)
        return {
            "tl": rect.topLeft(), "tr": rect.topRight(), "bl": rect.bottomLeft(), "br": rect.bottomRight(),
            "rot": QPointF(rect.center().x(), rect.top() - up),
        }, r

    def _free_hit(self, pos: QPointF) -> str | None:
        if not self._free_active():
            return None
        handles, r = self.free_handles()
        for name, c in handles.items():
            if (pos - c).manhattanLength() <= r * 1.8:
                return name
        return None

    def _paint_free_handles(self, painter: QPainter) -> None:
        handles, r = self.free_handles()
        top = QPointF(self.rect().center().x(), self.rect().top())
        pen = QPen(QColor("#1f6feb"), 1.5)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.drawLine(top, handles["rot"])
        painter.setBrush(QColor("white"))
        for name, c in handles.items():
            if name == "rot":
                painter.setBrush(QColor("#1f6feb"))
                painter.drawEllipse(c, r, r)
                painter.setBrush(QColor("white"))
            else:
                painter.drawRect(QRectF(c.x() - r * 0.8, c.y() - r * 0.8, r * 1.6, r * 1.6))

    def _deco_on(self) -> bool:
        prj = self.view.project
        return prj is not None and prj.style.deco != "none" and prj.layout_kind != "shape"

    def _paint_deco(self, painter: QPainter) -> None:
        r = self.cell.rect
        items = deco_for(r.w, r.h, self.view.project.style.deco, self.cell.path.name, self.index)
        if not items:
            return
        painter.save()
        painter.translate(r.x, r.y)
        painter.setPen(Qt.PenStyle.NoPen)
        for it in items:
            if isinstance(it, Tape):
                poly = QPolygonF([QPointF(x, y) for x, y in tape_polygon(it)])
                painter.setBrush(QColor(0, 0, 0, 38))
                painter.drawPolygon(poly.translated(0.25, 0.45))
                painter.setBrush(QColor(*it.color))
                painter.drawPolygon(poly)
            elif isinstance(it, Pin):
                c = QPointF(it.cx, it.cy)
                painter.setBrush(QColor(0, 0, 0, 60))
                painter.drawEllipse(c + QPointF(0.9, 1.4), it.r * 1.05, it.r * 1.05)
                base = QColor(it.color)
                g = QRadialGradient(c + QPointF(-it.r * 0.35, -it.r * 0.4), it.r * 1.3)
                g.setColorAt(0, base.lighter(165))
                g.setColorAt(0.45, base)
                g.setColorAt(1, base.darker(170))
                painter.setBrush(QBrush(g))
                painter.drawEllipse(c, it.r, it.r)
        painter.restore()

    def shape(self) -> QPainterPath:
        p = QPainterPath()
        p.addRect(self.rect())
        if self._free_active():
            handles, r = self.free_handles()
            for c in handles.values():
                p.addEllipse(c, r * 1.8, r * 1.8)
        return p

    def remove_button(self) -> tuple[QPointF, float]:
        """Centre and radius (mm) of the "remove" button, constant size on screen."""
        scale = self.view.transform().m11() or 1.0
        r = 13.0 / scale
        inner = qrect(self.inner())
        r = min(r, inner.width() / 4, inner.height() / 4)
        return QPointF(inner.left() + r + 4.0 / scale, inner.top() + r + 4.0 / scale), r

    def swap_button(self) -> tuple[QPointF, float]:
        """Centre and radius of the "swap" handle, right of the remove button."""
        c, r = self.remove_button()
        return QPointF(c.x() + 2.5 * r, c.y()), r

    def _on_swap_button(self, pos: QPointF) -> bool:
        c, r = self.swap_button()
        return (pos - c).manhattanLength() <= r * 1.3

    def dpi(self) -> float:
        info = self.info
        if info is None:
            return 0.0
        prj = self.view.project
        return cell_dpi(info.width, info.height, self.cell.rect, prj.style.border_mm, self.crop().zoom, frame=prj.frame)

    # painting ------------------------------------------------------
    def paint(self, painter: QPainter, option, widget=None) -> None:
        prj = self.view.project
        style = prj.style
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        outer = self.rect()
        inner = qrect(self.inner())
        polaroid = prj.frame == "polaroid"
        radius = 0.0 if polaroid else style.radius_mm
        if self.view.shape_path is not None and abs(self.cell.angle) < 0.01:
            painter.setClipPath(self.view.shape_path)
        if style.shadow:
            painter.setPen(Qt.PenStyle.NoPen)
            dx, dy = SHADOW_OFFSET_MM
            for grow, alpha in ((1.2, 18), (0.7, 26), (0.25, 40)):
                painter.setBrush(QColor(0, 0, 0, alpha))
                painter.drawRoundedRect(outer.translated(dx, dy).adjusted(-grow, -grow, grow, grow), radius + grow, radius + grow)
        if polaroid:
            painter.fillRect(outer, QColor(POLAROID_COLOR))
            text = prj.captions.get(self.cell.path, "").strip()
            if text:
                paint_caption(painter, text, qrect(caption_area(self.cell.rect)))
        elif style.border_mm > 0:
            path = QPainterPath()
            path.addRoundedRect(outer, radius, radius)
            painter.fillPath(path, QColor(style.border_color))
        inner_r = max(0.0, radius - style.border_mm) if style.border_mm > 0 else radius
        clip = QPainterPath()
        clip.addRoundedRect(inner, inner_r, inner_r)
        painter.save()
        painter.setClipPath(clip, Qt.ClipOperation.IntersectClip)
        info = self.info
        img = adjusted(self.view.proxies.get(self.cell.path), prj.adjust_for(self.cell.path)) if info else None
        if info is not None and img is not None and inner.width() > 0 and inner.height() > 0:
            box = crop_box(info.width, info.height, inner.width() / inner.height(), self.crop())
            x0, y0, x1, y1 = info.source_box(box, img.width(), img.height())
            painter.drawImage(inner, img, QRectF(x0, y0, x1 - x0, y1 - y0))
        else:
            painter.fillRect(inner, QColor("#c8c8c8"))
            painter.setPen(QColor("#555"))
            f = QFont()
            f.setPointSizeF(4)
            painter.setFont(f)
            painter.drawText(inner, Qt.AlignmentFlag.AlignCenter, "fehlt" if info is None else "lädt …")
        painter.restore()

        if self._deco_on():
            self._paint_deco(painter)
        if self.view.show_ampel and info is not None:
            status = prj.thresholds.status(self.dpi())
            r = 2.6
            c = QPointF(inner.right() - r - 2, inner.top() + r + 2)
            painter.setPen(QPen(QColor("white"), 0.6))
            painter.setBrush(STATUS_COLORS[status])
            painter.drawEllipse(c, r, r)
        if self.cell.path in prj.focus:
            painter.setPen(QPen(QColor("white"), 0.5))
            painter.setBrush(QColor(0, 0, 0, 150))
            star = QRectF(inner.left() + 2, inner.top() + 2, 7, 5)
            painter.drawRoundedRect(star, 1, 1)
            f = QFont()
            f.setPointSizeF(3.2)
            painter.setFont(f)
            painter.drawText(star, Qt.AlignmentFlag.AlignCenter, "★")
        if self.cell.path in prj.locked:
            self._paint_lock(painter, inner)
        if self._hover and self.view.drag_target < 0 and not self.view.freeform:
            c, r = self.remove_button()
            painter.setPen(QPen(QColor("white"), r * 0.12))
            painter.setBrush(QColor(20, 20, 20, 190))
            painter.drawEllipse(c, r, r)
            d = r * 0.42
            painter.setPen(QPen(QColor("white"), r * 0.18, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(c + QPointF(-d, -d), c + QPointF(d, d))
            painter.drawLine(c + QPointF(-d, d), c + QPointF(d, -d))
            # swap handle: two opposite arrows
            c, r = self.swap_button()
            painter.setPen(QPen(QColor("white"), r * 0.12))
            painter.setBrush(QColor(20, 20, 20, 190))
            painter.drawEllipse(c, r, r)
            pen = QPen(QColor("white"), r * 0.14, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            d, e, h = r * 0.5, r * 0.22, r * 0.2
            for y, sgn in ((-h, 1), (h, -1)):
                tip = c + QPointF(sgn * d, y)
                painter.drawLine(c + QPointF(-sgn * d, y), tip)
                painter.drawLine(tip, tip + QPointF(-sgn * e, -e))
                painter.drawLine(tip, tip + QPointF(-sgn * e, e))
        if self.view.swap_source == self.index:
            pen = QPen(QColor("#e8590c"), 3, Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(QColor(232, 89, 12, 40))
            painter.drawRect(outer)
        if self.view.drag_target == self.index:
            pen = QPen(QColor("#2e9d4f"), 4)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(QColor(46, 157, 79, 60))
            painter.drawRect(outer)
        if self.view.selected == self.index:
            pen = QPen(QColor("#1f6feb"), 2)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(outer)

    def _paint_lock(self, painter: QPainter, inner: QRectF) -> None:
        """Padlock badge in the lower left corner of a locked cell."""
        scale = self.view.transform().m11() or 1.0
        r = min(11.0 / scale, inner.width() / 5, inner.height() / 5)
        c = QPointF(inner.left() + r + 4.0 / scale, inner.bottom() - r - 4.0 / scale)
        painter.save()
        painter.setPen(QPen(QColor("white"), r * 0.1))
        painter.setBrush(QColor(20, 20, 20, 190))
        painter.drawEllipse(c, r, r)
        body = QRectF(c.x() - r * 0.42, c.y() - r * 0.08, r * 0.84, r * 0.6)
        painter.setPen(QPen(QColor("white"), r * 0.13))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawArc(QRectF(c.x() - r * 0.27, c.y() - r * 0.55, r * 0.54, r * 0.6), 0, 180 * 16)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("white"))
        painter.drawRoundedRect(body, r * 0.08, r * 0.08)
        painter.restore()

    # interaction ---------------------------------------------------
    def hoverEnterEvent(self, event) -> None:
        info = self.info
        if info is not None:
            dpi = self.dpi()
            status = STATUS_LABELS[self.view.project.thresholds.status(dpi)]
            self.setToolTip(
                f"{info.path.name}\n{info.width} × {info.height} px\n"
                f"effektiv {dpi:.0f} dpi ({status})\n"
                "Ziehen: Ausschnitt verschieben · Mausrad: zoomen\n"
                "⇄ ziehen (oder Strg+Ziehen): mit anderem Feld tauschen oder zurück in den Fotopool\n"
                "  in derselben Reihe: davor/dahinter einfügen, die Reihe rückt nach (Umschalt: tauschen)\n"
                "Doppelklick: Ausschnitt zurücksetzen · ×: aus der Collage nehmen"
                + ("\nDoppelklick auf den weißen Rand unten: beschriften" if self.view.project.frame == "polaroid" else "")
                + ("\n🔒 gesperrt: bleibt beim Neu-Anordnen an seinem Platz (L)" if self.cell.path in self.view.project.locked
                   else "\nL: Feld sperren – bleibt beim Neu-Anordnen an seinem Platz")
            )
        self._hover = True
        self.update()
        super().hoverEnterEvent(event)

    def hoverLeaveEvent(self, event) -> None:
        self._hover = False
        self.update()
        super().hoverLeaveEvent(event)

    def _on_remove_button(self, pos: QPointF) -> bool:
        c, r = self.remove_button()
        return (pos - c).manhattanLength() <= r * 1.3

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            event.ignore()
            return
        if self.view.swap_source >= 0:  # "swap with …": this is the target
            src = self.view.swap_source
            self.view.set_swap_source(-1)
            if src != self.index:
                self.view.swapRequested.emit(src, self.index)
            event.accept()
            return
        if self.view.freeform:  # handles and moving instead of crop and hover buttons
            mode = self._free_hit(event.pos()) or "move"
            self.view.select(self.index)
            self._start_free(mode, event)
            event.accept()
            return
        if self._hover and self._on_remove_button(event.pos()):
            self.view.removeRequested.emit(self.index)
            event.accept()
            return
        if self._hover and self._on_swap_button(event.pos()):
            self.view.select(self.index)
            self._press = event.pos()
            self._press_crop = None
            self._drag_mode = True  # dragging the handle swaps, like Strg+drag
            event.accept()
            return
        self.view.select(self.index)
        self._press = event.pos()  # item coordinates: follows the rotation
        self._press_crop = self.crop()
        self._drag_mode = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        if not self._drag_mode:
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        event.accept()

    def _start_free(self, mode: str, event) -> None:
        self.start_free(mode, event.scenePos())

    def start_free(self, mode: str, scene_pos: QPointF) -> None:
        r = self.cell.rect
        opposite = {"tl": "br", "tr": "bl", "bl": "tr", "br": "tl"}
        handles, _ = self.free_handles()
        anchor = self.mapToScene(handles[opposite[mode]]) if mode in opposite else None
        self._free = {
            "mode": mode, "press": scene_pos, "rect": Rect(r.x, r.y, r.w, r.h), "angle": self.cell.angle,
            "anchor": anchor, "sx": 1 if mode in ("tr", "br") else -1, "sy": 1 if mode in ("bl", "br") else -1,
        }
        self.setCursor(Qt.CursorShape.ClosedHandCursor if mode == "move" else Qt.CursorShape.CrossCursor)

    def _free_move(self, event) -> None:
        self.free_move(event.scenePos(), bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))

    def free_move(self, m: QPointF, shift: bool) -> None:
        st = self._free
        r0: Rect = st["rect"]
        area = self.view.content_rect()
        rect, angle = r0, st["angle"]
        if st["mode"] == "move":
            d = m - st["press"]
            x = min(max(r0.x + d.x(), area.x), area.x + area.w - r0.w)
            y = min(max(r0.y + d.y(), area.y), area.y + area.h - r0.h)
            rect = Rect(x, y, r0.w, r0.h)
        elif st["mode"] == "rot":
            c = QPointF(r0.x + r0.w / 2, r0.y + r0.h / 2)
            a = math.degrees(math.atan2(m.y() - c.y(), m.x() - c.x())) + 90.0
            a = (a + 180.0) % 360.0 - 180.0
            if not shift:  # snap to straight and to 15° steps
                near = round(a / 15.0) * 15.0
                a = near if abs(a - near) < 2.5 else round(a)
            angle = a
        else:
            th = math.radians(st["angle"])
            ca, sa = math.cos(th), math.sin(th)
            a = st["anchor"]
            vx, vy = m.x() - a.x(), m.y() - a.y()
            lx, ly = vx * ca + vy * sa, -vx * sa + vy * ca
            w, h = max(MIN_FREE_MM, lx * st["sx"]), max(MIN_FREE_MM, ly * st["sy"])
            if not shift:  # keep the proportions unless Shift is held
                k = max(w / r0.w, h / r0.h)
                w, h = r0.w * k, r0.h * k
            w, h = min(w, area.w), min(h, area.h)
            ox, oy = st["sx"] * w / 2, st["sy"] * h / 2
            cx, cy = a.x() + ox * ca - oy * sa, a.y() + ox * sa + oy * ca
            x = min(max(cx - w / 2, area.x), area.x + area.w - w)
            y = min(max(cy - h / 2, area.y), area.y + area.h - h)
            rect = Rect(x, y, w, h)
        cell = self.cell
        cell.rect, cell.angle = rect, angle
        self.sync_transform()
        self.update()
        self.view.viewport().update()

    def end_free(self) -> None:
        st, self._free = self._free, None
        self.setCursor(Qt.CursorShape.SizeAllCursor)
        c = self.cell
        if c.rect.to_list() != st["rect"].to_list() or c.angle != st["angle"]:
            self.view.geometryEdited.emit(self.index, st["rect"], st["angle"])

    def mouseMoveEvent(self, event) -> None:
        if self._free is not None:
            self._free_move(event)
            return
        if self._press is None:
            return
        delta = event.pos() - self._press
        if self._drag_mode:
            if delta.manhattanLength() > 3:
                self._press = None
                self._start_swap_drag()
            return
        info = self.info
        if info is None:
            return
        inner = self.inner()
        start = self._press_crop or Crop()
        vw, vh = visible_pixels(info.width, info.height, inner.aspect)
        f = vw / start.zoom / inner.w  # photo px per mm
        moved = Crop(start.zoom, start.cx - delta.x() * f / info.width, start.cy - delta.y() * f / info.height)
        self.view.crop_edited(self.index, clamp_crop(info.width, info.height, inner.aspect, moved), final=False)

    def mouseReleaseEvent(self, event) -> None:
        if self._free is not None:
            self.end_free()
            return
        if self._press is not None and not self._drag_mode and self._press_crop is not None:
            if self.crop() != self._press_crop:
                self.view.crop_edited(self.index, self.crop(), final=True, before=self._press_crop)
            elif self.crop() == Crop():
                self.view.project.crops.pop(self.cell.path, None)
        self._press = None
        self._press_crop = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def mouseDoubleClickEvent(self, event) -> None:
        if self.view.freeform or self._on_remove_button(event.pos()):
            return
        inner = self.inner()
        if self.view.project.frame == "polaroid" and event.pos().y() > inner.y + inner.h:
            self.view.captionRequested.emit(self.index)
            return
        self.view.crop_edited(self.index, Crop(), final=True, before=self.crop())

    def wheelEvent(self, event) -> None:
        info = self.info
        if info is None:
            return
        inner = self.inner()
        crop = self.crop()
        steps = event.delta() / 120.0
        zoom = min(8.0, max(1.0, crop.zoom * (1.15**steps)))
        if zoom == crop.zoom:
            event.accept()
            return
        x0, y0, x1, y1 = crop_box(info.width, info.height, inner.aspect, crop)
        pos = event.pos()
        rx = min(max((pos.x() - inner.x) / inner.w, 0.0), 1.0)
        ry = min(max((pos.y() - inner.y) / inner.h, 0.0), 1.0)
        px, py = x0 + rx * (x1 - x0), y0 + ry * (y1 - y0)
        nw, nh = (x1 - x0) * crop.zoom / zoom, (y1 - y0) * crop.zoom / zoom
        nx0, ny0 = px - rx * nw, py - ry * nh
        new = Crop(zoom, (nx0 + nw / 2) / info.width, (ny0 + nh / 2) / info.height)
        self.view.crop_edited(
            self.index, clamp_crop(info.width, info.height, inner.aspect, new), final=True, before=crop, merge=True
        )
        event.accept()

    def contextMenuEvent(self, event) -> None:
        self.view.select(self.index)
        self.view.cellMenuRequested.emit(self.index, event.screenPos())

    def _start_swap_drag(self) -> None:
        drag = QDrag(self.view)
        mime = QMimeData()
        mime.setData(MIME_CELL, QByteArray(str(self.index).encode()))
        drag.setMimeData(mime)
        img = self.view.proxies.get(self.cell.path)
        if img is not None:
            from PySide6.QtGui import QPixmap

            drag.setPixmap(QPixmap.fromImage(img.scaled(96, 96, Qt.AspectRatioMode.KeepAspectRatio)))
        drag.exec(Qt.DropAction.MoveAction)


class OverlayItem(QGraphicsItem):
    def __init__(self, view: "CanvasView"):
        super().__init__()
        self.view = view
        self.setZValue(10000)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    def boundingRect(self) -> QRectF:
        return self.view.canvas_rect().adjusted(-30, -30, 30, 30)

    def paint(self, painter: QPainter, option, widget=None) -> None:
        prj = self.view.project
        if prj is None:
            return
        p = prj.profile
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        trim = QRectF(0, 0, p.width_mm, p.height_mm)
        canvas = self.view.canvas_rect()
        if self.view.show_guides:
            if p.bleed_mm > 0:
                outside = QPainterPath()
                outside.addRect(canvas)
                inner = QPainterPath()
                inner.addRect(trim)
                painter.fillPath(outside.subtracted(inner), QColor(255, 255, 255, 110))
                pen = QPen(QColor("#d93636"), 1)
                pen.setCosmetic(True)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(trim)
            if p.safety_mm > 0:
                pen = QPen(QColor("#1f6feb"), 1, Qt.PenStyle.DashLine)
                pen.setCosmetic(True)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                s = p.safety_mm
                painter.drawRect(trim.adjusted(s, s, -s, -s))
        if self.view.show_zones:
            painter.save()
            painter.setClipRect(canvas)
            pen = QPen(QColor(217, 54, 54, 220), 1)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(QColor(217, 54, 54, 70))
            for z in p.zones:
                r = QRectF(z.x, z.y, z.w, z.h)
                if z.kind == "ellipse":
                    painter.drawEllipse(r)
                else:
                    painter.drawRect(r)
            painter.restore()
        if not prj.cells and prj.photos:
            painter.setPen(QColor("#5f6368"))
            f = QFont()
            f.setPointSizeF(min(canvas.width(), canvas.height()) / 28)
            painter.setFont(f)
            painter.drawText(
                canvas.adjusted(20, 20, -20, -20),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                "Fotos aus dem Fotopool hierher ziehen\n(mehrere markieren geht auch)",
            )
        if self.view.drop_line is not None:  # insert marker while dragging a cell
            pen = QPen(QColor("#2e9d4f"), 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.drawLine(self.view.drop_line)
        if self.view.drag_add:
            pen = QPen(QColor("#2e9d4f"), 4, Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.setBrush(QColor(46, 157, 79, 35))
            painter.drawRect(canvas)
        # outline of the whole sheet
        pen = QPen(QColor(0, 0, 0, 90), 1)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(canvas)


class CanvasView(QGraphicsView):
    cellSelected = Signal(int)
    cropChanged = Signal(int, object, bool, object, bool)  # index, crop, final, before, merge
    swapRequested = Signal(int, int)
    moveRequested = Signal(int, int, bool)  # cell, next to this cell, after it (same row/column)
    photosDropped = Signal(list, int, bool)  # paths from the pool, cell index, replace
    filesDropped = Signal(list, int, bool)  # paths from the file manager, cell index, replace
    removeRequested = Signal(int)  # cell index
    dragHint = Signal(str)
    cellMenuRequested = Signal(int, object)
    zoomChanged = Signal(str)
    captionRequested = Signal(int)  # cell index
    geometryEdited = Signal(int, object, float)  # free mode: index, previous rect, previous angle

    def __init__(self, proxies: "ProxyCache", parent=None):
        super().__init__(parent)
        self.proxies = proxies
        self.project: Project | None = None
        self.infos: dict[Path, PhotoInfo] = {}
        self.faces: dict[Path, list] = {}  # detected faces for the smart crop
        self.selected = -1
        self.show_guides = True
        self.show_zones = True
        self.show_ampel = True
        self.shape_path: QPainterPath | None = None
        self.drag_target = -1  # cell highlighted for "replace"
        self.drag_add = False  # whole sheet highlighted for "add"
        self.swap_source = -1  # "swap with …" picked this cell; the next click swaps
        self.drop_line: QLineF | None = None  # where a dragged cell would be inserted
        self.freeform = False  # free arrangement: drag moves, handles resize and rotate
        self._free_item: "CellItem | None" = None  # handle drag routed by the view
        self.zoom: float | None = None  # None = whole page, else 1.0 = print size on screen
        self._pan: QPointF | None = None
        self._scene = QGraphicsScene(self)
        # few items whose geometry follows the project: no BSP index to keep in sync
        self._scene.setItemIndexMethod(QGraphicsScene.ItemIndexMethod.NoIndex)
        self.setScene(self._scene)
        self.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.FullViewportUpdate)
        self.setBackgroundBrush(QColor("#8a8f98"))
        self.setAcceptDrops(True)
        self._cells: list[CellItem] = []
        self._bg = BackgroundItem(self)
        self._overlay = OverlayItem(self)
        self._scene.addItem(self._bg)
        self._scene.addItem(self._overlay)
        proxies.ready.connect(lambda _p: self.viewport().update())

    # ------------------------------------------------------------ state
    def canvas_rect(self) -> QRectF:
        if self.project is None:
            return QRectF(0, 0, 100, 100)
        p = self.project.profile
        b = p.bleed_mm
        return QRectF(-b, -b, p.canvas_width_mm, p.canvas_height_mm)

    def set_project(self, project: "Project", infos: dict) -> None:
        self.project = project
        self.infos = infos
        self.rebuild()

    def rebuild(self) -> None:
        for item in self._cells:
            self._scene.removeItem(item)
        self._cells = []
        if self.project is None:
            return
        self._update_shape_path()
        self._bg.prepareGeometryChange()
        self._overlay.prepareGeometryChange()
        for i in range(len(self.project.cells)):
            item = CellItem(self, i)
            self._scene.addItem(item)
            self._cells.append(item)
        if self.selected >= len(self._cells):
            self.selected = -1
        self._scene.setSceneRect(self.canvas_rect().adjusted(-8, -8, 8, 8))
        self.fit()
        self.viewport().update()

    def refresh(self) -> None:
        self._update_shape_path()
        for item in self._cells:
            item.sync_transform()
        self.viewport().update()

    def _update_shape_path(self) -> None:
        prj = self.project
        if prj is None or prj.shape is None or prj.shape_box is None:
            self.shape_path = None
            return
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.OddEvenFill)
        for ring in rings_in_box(prj.shape, prj.shape_box):
            path.moveTo(float(ring[0][0]), float(ring[0][1]))
            for x, y in ring[1:]:
                path.lineTo(float(x), float(y))
            path.closeSubpath()
        self.shape_path = path

    def fit(self) -> None:
        if self.zoom is None:
            self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.fitInView(self._scene.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
        else:
            self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            s = self.zoom * self.screen_px_per_mm()
            self.setTransform(QTransform.fromScale(s, s))
        self.zoomChanged.emit(self.zoom_text())

    def set_freeform(self, on: bool) -> None:
        self.freeform = on
        for item in self._cells:
            item.setCursor(Qt.CursorShape.SizeAllCursor if on else Qt.CursorShape.OpenHandCursor)
        self.refresh()  # bounding boxes grow for the handles
        if on:
            self.dragHint.emit("Freiform: Foto ziehen = verschieben · Ecken = Größe (Umschalt: frei) · "
                               "Punkt oben = drehen · Rechtsklick: nach vorne/hinten")
        else:
            self.dragHint.emit("")

    def drawForeground(self, painter: QPainter, rect: QRectF) -> None:
        """Free mode: the handles of the selected photo stay visible above the others."""
        super().drawForeground(painter, rect)
        if self.freeform and 0 <= self.selected < len(self._cells):
            item = self._cells[self.selected]
            painter.save()
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setTransform(item.sceneTransform(), True)
            item._paint_free_handles(painter)
            painter.restore()

    def content_rect(self) -> Rect:
        from ..core.render import content_area

        return content_area(self.project.profile, self.project.style)

    def set_swap_source(self, index: int) -> None:
        self.swap_source = index
        self.dragHint.emit("Jetzt das Feld anklicken, mit dem getauscht werden soll (Esc: abbrechen)" if index >= 0 else "")
        self.viewport().update()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape and self.swap_source >= 0:
            self.set_swap_source(-1)
            event.accept()
            return
        super().keyPressEvent(event)

    def screen_px_per_mm(self) -> float:
        """Screen pixels (logical) per millimetre, from the monitor's physical size."""
        screen = self.screen()
        if screen is None:
            return 96 / 25.4
        dpi = screen.physicalDotsPerInch() / max(screen.devicePixelRatio(), 1e-6)
        if not 50 <= dpi <= 400:  # missing or implausible monitor data
            dpi = screen.logicalDotsPerInch()
        return dpi / 25.4

    def zoom_percent(self) -> float:
        return self.transform().m11() / self.screen_px_per_mm() * 100

    def zoom_text(self) -> str:
        return "ganze Seite" if self.zoom is None else f"{self.zoom_percent():.0f} %"

    def set_zoom(self, zoom: float | None) -> None:
        """``None`` shows the whole page; 1.0 shows the page in print size."""
        if zoom is not None:
            zoom = min(8.0, max(0.1, zoom))
        anchor = self.mapToScene(self.viewport().rect().center())
        self.zoom = zoom
        self.fit()
        if zoom is not None:
            self.centerOn(anchor)

    def zoom_by(self, factor: float) -> None:
        current = self.zoom if self.zoom is not None else self.zoom_percent() / 100
        self.set_zoom(current * factor)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.fit()

    def select(self, index: int) -> None:
        self.selected = index
        self.cellSelected.emit(index)
        self.viewport().update()

    def crop_edited(self, index: int, crop: Crop, final: bool, before: Crop | None = None, merge: bool = False):
        self.cropChanged.emit(index, crop, final, before, merge)

    def cell_dpis(self) -> list[tuple[int, float]]:
        return [(c.index, c.dpi()) for c in self._cells if c.info is not None]

    # ------------------------------------------------------------ mouse on empty area
    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.MiddleButton:  # pan the zoomed view
            self._pan = event.position()
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        if self.freeform and event.button() == Qt.MouseButton.LeftButton and 0 <= self.selected < len(self._cells):
            item = self._cells[self.selected]  # its handles win over photos lying on top of it
            scene_pos = self.mapToScene(event.position().toPoint())
            mode = item._free_hit(item.mapFromScene(scene_pos))
            if mode is not None:
                item.start_free(mode, scene_pos)
                self._free_item = item
                event.accept()
                return
        on_cell = any(isinstance(i, CellItem) for i in self.items(event.position().toPoint()))
        if not on_cell:
            self.select(-1)
            if self.swap_source >= 0:
                self.set_swap_source(-1)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._free_item is not None:
            shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self._free_item.free_move(self.mapToScene(event.position().toPoint()), shift)
            event.accept()
            return
        if self._pan is not None:
            d = event.position() - self._pan
            self._pan = event.position()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - round(d.x()))
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - round(d.y()))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._free_item is not None:
            item, self._free_item = self._free_item, None
            item.end_free()
            event.accept()
            return
        if self._pan is not None and event.button() == Qt.MouseButton.MiddleButton:
            self._pan = None
            self.viewport().unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:  # zoom the view
            steps = event.angleDelta().y() / 120
            if steps:
                self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
                current = self.zoom if self.zoom is not None else self.zoom_percent() / 100
                self.zoom = min(8.0, max(0.1, current * 1.2**steps))
                self.fit()
                self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
            event.accept()
            return
        item = self.itemAt(event.position().toPoint())
        if isinstance(item, CellItem):
            super().wheelEvent(event)
        elif self.zoom is not None:
            super().wheelEvent(event)  # scroll the zoomed view
        else:
            event.accept()

    # ------------------------------------------------------------ drag & drop
    def _cell_at(self, pos) -> int:
        for item in self.items(pos):
            if isinstance(item, CellItem):
                return item.index
        return -1

    def _set_drag_state(self, target: int, add: bool, hint: str) -> None:
        if (target, add) != (self.drag_target, self.drag_add):
            self.drag_target, self.drag_add = target, add
            self.viewport().update()
            self.dragHint.emit(hint)

    def _replace_mode(self, event) -> bool:
        return bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)

    def dragEnterEvent(self, event) -> None:
        md = event.mimeData()
        if md.hasFormat(MIME_CELL) or md.hasFormat(MIME_PHOTO) or md.hasUrls():
            event.acceptProposedAction()
            self.dragMoveEvent(event)
        else:
            event.ignore()

    def _move_plan(self, event, src: int, target: int) -> tuple[bool, QLineF] | None:
        """For a cell dragged onto another one of the same row (column): insert it before
        or after the target, depending on the half it is over, and the marker line for it.
        Shift keeps the plain swap."""
        prj = self.project
        if prj is None or target < 0 or event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            return None
        line = prj.shared_line(src, target)
        if line is None:
            return None
        vertical = line[0]
        r = prj.cells[target].rect
        p = self.mapToScene(event.position().toPoint())
        after = p.y() > r.y + r.h / 2 if vertical else p.x() > r.x + r.w / 2
        if prj.move_plan(src, target, after) is None:
            return None
        d = prj.style.gap_mm / 2
        if vertical:
            y = r.y + r.h + d if after else r.y - d
            return after, QLineF(r.x, y, r.x + r.w, y)
        x = r.x + r.w + d if after else r.x - d
        return after, QLineF(x, r.y, x, r.y + r.h)

    def _set_drop_line(self, line: "QLineF | None") -> None:
        if line != self.drop_line:
            self.drop_line = line
            self._overlay.update()
            self.viewport().update()

    def dragMoveEvent(self, event) -> None:
        md = event.mimeData()
        cell = self._cell_at(event.position().toPoint())
        if md.hasFormat(MIME_CELL):
            src = int(bytes(md.data(MIME_CELL)).decode())
            plan = self._move_plan(event, src, cell) if cell != src else None
            self._set_drop_line(plan[1] if plan else None)
            if plan is not None:
                self._set_drag_state(-1, False, "Loslassen: hier einfügen, die Reihe rückt nach · mit Umschalt: Fotos tauschen")
            elif cell >= 0 and cell != src:
                self._set_drag_state(cell, False, "Loslassen: Fotos tauschen")
            else:
                self._set_drag_state(-1, False, "Auf ein anderes Foto ziehen zum Tauschen, auf den Fotopool zum Entfernen")
            event.acceptProposedAction()
            return
        if md.hasFormat(MIME_PHOTO) or md.hasUrls():
            if self._replace_mode(event) and cell >= 0:
                self._set_drag_state(cell, False, "Loslassen: Foto ersetzen")
            else:
                self._set_drag_state(-1, True, "Loslassen: zur Collage hinzufügen · mit Strg auf ein Foto: ersetzen")
            event.acceptProposedAction()
            return
        event.ignore()

    def dragLeaveEvent(self, event) -> None:
        self._set_drop_line(None)
        self._set_drag_state(-1, False, "")
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        md = event.mimeData()
        target = self._cell_at(event.position().toPoint())
        replace = self._replace_mode(event) and target >= 0
        self._set_drop_line(None)
        self._set_drag_state(-1, False, "")
        if md.hasFormat(MIME_CELL):
            src = int(bytes(md.data(MIME_CELL)).decode())
            plan = self._move_plan(event, src, target) if target != src else None
            if plan is not None:
                self.moveRequested.emit(src, target, plan[0])
            elif target >= 0 and target != src:
                self.swapRequested.emit(src, target)
            event.acceptProposedAction()
        elif md.hasFormat(MIME_PHOTO):
            paths = [Path(line) for line in bytes(md.data(MIME_PHOTO)).decode().splitlines() if line]
            if paths:
                self.photosDropped.emit(paths, target, replace)
            event.acceptProposedAction()
        elif md.hasUrls():
            paths = [Path(u.toLocalFile()) for u in md.urls() if u.isLocalFile()]
            paths = [p for p in paths if p.is_dir() or is_supported(p)]
            if paths:
                self.filesDropped.emit(paths, target, replace)
            event.acceptProposedAction()
