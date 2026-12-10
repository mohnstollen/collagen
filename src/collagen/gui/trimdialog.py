"""Dialog "Zuschneiden": cut a section out of a photo (non-destructive).

The whole photo is shown with a frame on top: drag inside it to move it, drag
its corners and edges to resize it, drag outside it to draw a new one. With
"Seitenverhältnis des Feldes beibehalten" the frame keeps the shape of the
photo's cell, so the photo fits the collage as it is; without it the section
can have any shape and the collage is arranged anew around it.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

MIN_FRACTION = 0.05  # smallest section: 5 % of the photo's width or height
HANDLE = 7.0  # half size of a handle in screen pixels


class TrimView(QWidget):
    """The photo with the trim frame. Coordinates of the frame: photo pixels."""

    changed = Signal()

    def __init__(self, image: QImage, size: tuple[int, int], parent=None):
        super().__init__(parent)
        self.image = image
        self.pw, self.ph = size
        self.rect_px = QRectF(0, 0, self.pw, self.ph)
        self.aspect: float | None = None  # width / height of the frame, None = free
        self._drag: str | None = None  # "move", "new" or the handle: "l", "tr" …
        self._start = QPointF()
        self._start_rect = QRectF()
        self.setMouseTracking(True)
        self.setMinimumSize(320, 240)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def sizeHint(self) -> QSize:
        return QSize(760, 520)

    # ------------------------------------------------------------ geometry
    def _scale(self) -> tuple[float, float, float]:
        """Screen pixels per photo pixel and the offset of the photo on screen."""
        s = min(self.width() / self.pw, self.height() / self.ph)
        return s, (self.width() - self.pw * s) / 2, (self.height() - self.ph * s) / 2

    def to_screen(self, r: QRectF) -> QRectF:
        s, ox, oy = self._scale()
        return QRectF(ox + r.x() * s, oy + r.y() * s, r.width() * s, r.height() * s)

    def to_photo(self, p: QPointF) -> QPointF:
        s, ox, oy = self._scale()
        return QPointF((p.x() - ox) / s, (p.y() - oy) / s)

    def handles(self) -> dict[str, QPointF]:
        r = self.to_screen(self.rect_px)
        cx, cy = r.center().x(), r.center().y()
        return {"tl": r.topLeft(), "t": QPointF(cx, r.top()), "tr": r.topRight(), "r": QPointF(r.right(), cy),
                "br": r.bottomRight(), "b": QPointF(cx, r.bottom()), "bl": r.bottomLeft(), "l": QPointF(r.left(), cy)}

    def _hit(self, pos: QPointF) -> str | None:
        for name, p in self.handles().items():
            if abs(pos.x() - p.x()) <= HANDLE + 2 and abs(pos.y() - p.y()) <= HANDLE + 2:
                return name
        return "move" if self.to_screen(self.rect_px).contains(pos) else None

    # ------------------------------------------------------------ the frame
    def set_rect(self, r: QRectF) -> None:
        self.rect_px = self._fit(r.normalized())
        self.update()
        self.changed.emit()

    def set_aspect(self, aspect: float | None) -> None:
        """Lock the frame to ``aspect`` (keeping its centre and as much as possible of it)."""
        self.aspect = aspect
        if aspect is not None:
            r = self.rect_px
            w = min(r.width(), r.height() * aspect)
            h = w / aspect
            self.set_rect(QRectF(r.center().x() - w / 2, r.center().y() - h / 2, w, h))
        else:
            self.update()

    def whole(self) -> None:
        """The whole photo (with a locked aspect: the largest frame that fits)."""
        if self.aspect is None:
            self.set_rect(QRectF(0, 0, self.pw, self.ph))
            return
        w = min(self.pw, self.ph * self.aspect)
        h = w / self.aspect
        self.set_rect(QRectF((self.pw - w) / 2, (self.ph - h) / 2, w, h))

    def _fit(self, r: QRectF) -> QRectF:
        """Inside the photo, not too small, and in the locked aspect."""
        mw, mh = self.pw * MIN_FRACTION, self.ph * MIN_FRACTION
        w, h = max(r.width(), mw), max(r.height(), mh)
        if self.aspect is not None:
            if w / h > self.aspect:
                h = w / self.aspect
            else:
                w = h * self.aspect
            k = min(1.0, self.pw / w, self.ph / h)  # too large for the photo: smaller, same shape
            w, h = w * k, h * k
        else:
            w, h = min(w, self.pw), min(h, self.ph)
        x = min(max(r.center().x() - w / 2, 0.0), self.pw - w)
        y = min(max(r.center().y() - h / 2, 0.0), self.ph - h)
        return QRectF(x, y, w, h)

    def _resized(self, handle: str, p: QPointF) -> QRectF:
        """The frame while ``handle`` is dragged to ``p`` (photo pixels); the opposite
        side or corner stays where it is."""
        r = self._start_rect
        left, top, right, bottom = r.left(), r.top(), r.right(), r.bottom()
        x = min(max(p.x(), 0.0), float(self.pw))
        y = min(max(p.y(), 0.0), float(self.ph))
        if "l" in handle:
            left = min(x, right - self.pw * MIN_FRACTION)
        if "r" in handle:
            right = max(x, left + self.pw * MIN_FRACTION)
        if "t" in handle:
            top = min(y, bottom - self.ph * MIN_FRACTION)
        if "b" in handle:
            bottom = max(y, top + self.ph * MIN_FRACTION)
        if self.aspect is None:
            return QRectF(left, top, right - left, bottom - top)
        a = self.aspect
        w, h = right - left, bottom - top
        if handle in ("l", "r"):  # width leads, height grows around the middle
            h = w / a
            cy = r.center().y()
            top, bottom = cy - h / 2, cy + h / 2
        elif handle in ("t", "b"):
            w = h * a
            cx = r.center().x()
            left, right = cx - w / 2, cx + w / 2
        else:  # corner: the larger change leads, the opposite corner stays
            if w / h > a:
                h = w / a
            else:
                w = h * a
            # room up to the photo's edges from the fixed corner
            room_w = right if "l" in handle else self.pw - left
            room_h = bottom if "t" in handle else self.ph - top
            k = min(1.0, room_w / w, room_h / h)
            w, h = w * k, h * k
            if "l" in handle:
                left = right - w
            else:
                right = left + w
            if "t" in handle:
                top = bottom - h
            else:
                bottom = top + h
        return QRectF(left, top, right - left, bottom - top)

    # ------------------------------------------------------------ mouse
    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        pos = event.position()
        self._drag = self._hit(pos) or "new"
        r = self.rect_px
        if self._drag == "move" and r.width() >= self.pw - 0.5 and r.height() >= self.ph - 0.5:
            self._drag = "new"  # the frame is the whole photo: nothing to move, draw a new one
        self._start = self.to_photo(pos)
        self._start_rect = QRectF(self.rect_px)

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        if self._drag is None:
            hit = self._hit(pos)
            shapes = {"tl": Qt.CursorShape.SizeFDiagCursor, "br": Qt.CursorShape.SizeFDiagCursor,
                      "tr": Qt.CursorShape.SizeBDiagCursor, "bl": Qt.CursorShape.SizeBDiagCursor,
                      "l": Qt.CursorShape.SizeHorCursor, "r": Qt.CursorShape.SizeHorCursor,
                      "t": Qt.CursorShape.SizeVerCursor, "b": Qt.CursorShape.SizeVerCursor,
                      "move": Qt.CursorShape.SizeAllCursor}
            self.setCursor(shapes.get(hit, Qt.CursorShape.CrossCursor))
            return
        p = self.to_photo(pos)
        if self._drag == "move":
            d = p - self._start
            r = self._start_rect.translated(d)
            x = min(max(r.x(), 0.0), self.pw - r.width())
            y = min(max(r.y(), 0.0), self.ph - r.height())
            self.rect_px = QRectF(x, y, r.width(), r.height())
            self.update()
            self.changed.emit()
            return
        if self._drag == "new":
            if (p - self._start).manhattanLength() < 4 / max(self._scale()[0], 1e-6):
                return
            # a new frame from the press point: like dragging the corner of a tiny frame
            self._start_rect = QRectF(self._start, self._start)
            handle = ("t" if p.y() < self._start.y() else "b") + ("l" if p.x() < self._start.x() else "r")
            self.rect_px = self._fit(self._resized(handle, p))
        else:
            self.rect_px = self._fit(self._resized(self._drag, p))
        self.update()
        self.changed.emit()

    def mouseReleaseEvent(self, event) -> None:
        self._drag = None

    # ------------------------------------------------------------ painting
    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(40, 40, 40))
        photo = self.to_screen(QRectF(0, 0, self.pw, self.ph))
        p.drawImage(photo, self.image)
        frame = self.to_screen(self.rect_px)
        outside = QPainterPath()
        outside.setFillRule(Qt.FillRule.OddEvenFill)
        outside.addRect(photo)
        outside.addRect(frame)
        p.fillPath(outside, QColor(0, 0, 0, 150))
        p.setPen(QPen(QColor(255, 255, 255, 90), 1))
        for i in (1, 2):  # thirds
            x = frame.left() + frame.width() * i / 3
            y = frame.top() + frame.height() * i / 3
            p.drawLine(QPointF(x, frame.top()), QPointF(x, frame.bottom()))
            p.drawLine(QPointF(frame.left(), y), QPointF(frame.right(), y))
        p.setPen(QPen(QColor("white"), 1.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(frame)
        p.setBrush(QColor("white"))
        p.setPen(QPen(QColor(0, 0, 0, 160), 1))
        for name, c in self.handles().items():
            if self.aspect is not None and len(name) == 1:
                continue  # with a locked shape the corners are enough
            p.drawRect(QRectF(c.x() - HANDLE / 2 - 1, c.y() - HANDLE / 2 - 1, HANDLE + 2, HANDLE + 2))
        p.end()


class TrimDialog(QDialog):
    """``image``: preview of the whole photo; ``size``: its size in pixels;
    ``start``: the section shown now (x0, y0, x1, y1, 0..1); ``cell_aspect``:
    width / height of the photo's cell."""

    def __init__(self, image: QImage, size: tuple[int, int], start: tuple[float, float, float, float],
                 cell_aspect: float, name: str = "", keep: bool = True, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Zuschneiden – {name}" if name else "Zuschneiden")
        self.pw, self.ph = size
        self.cell_aspect = cell_aspect
        lay = QVBoxLayout(self)
        hint = QLabel("Rahmen verschieben oder an den Ecken ziehen – außerhalb ziehen zeichnet einen neuen. "
                      "Das Original bleibt unverändert.")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        self.view = TrimView(image, size)
        x0, y0, x1, y1 = start
        self.view.rect_px = QRectF(x0 * self.pw, y0 * self.ph, (x1 - x0) * self.pw, (y1 - y0) * self.ph)
        lay.addWidget(self.view, 1)
        row = QHBoxLayout()
        self.keep = QCheckBox("Seitenverhältnis des Feldes beibehalten")
        self.keep.setToolTip("Der Rahmen hat die Form des Feldes in der Collage: das Foto passt wieder genau "
                             "hinein, die übrigen Fotos bleiben, wo sie sind.\nOhne Häkchen ist jede Form möglich; "
                             "die Collage wird dann neu angeordnet (Rückgängig mit Strg+Z).")
        self.keep.setChecked(keep)
        self.keep.toggled.connect(self._on_keep)
        row.addWidget(self.keep)
        row.addStretch(1)
        self.size_label = QLabel()
        row.addWidget(self.size_label)
        lay.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Zuschneiden")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Abbrechen")
        self.whole_btn = QPushButton("Ganzes Foto")
        self.whole_btn.setToolTip("Rahmen auf das ganze Foto setzen – mit „Zuschneiden“ wird ein Zuschnitt aufgehoben")
        self.whole_btn.clicked.connect(self.view.whole)
        buttons.addButton(self.whole_btn, QDialogButtonBox.ButtonRole.ResetRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.view.changed.connect(self._update_label)
        self._on_keep(keep)
        self.resize(820, 640)
        from .similardialog import fit_screen

        fit_screen(self)

    def _on_keep(self, on: bool) -> None:
        self.view.set_aspect(self.cell_aspect if on else None)
        self._update_label()

    def _update_label(self) -> None:
        r = self.view.rect_px
        self.size_label.setText(f"{r.width():.0f} × {r.height():.0f} px")

    def trim(self) -> tuple[float, float, float, float] | None:
        """The section (0..1), None for the whole photo."""
        r = self.view.rect_px
        t = (r.left() / self.pw, r.top() / self.ph, r.right() / self.pw, r.bottom() / self.ph)
        whole = t[0] < 0.002 and t[1] < 0.002 and t[2] > 0.998 and t[3] > 0.998
        return None if whole else t
