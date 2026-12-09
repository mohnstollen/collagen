"""Photo pool side bar: all imported photos, marked as used / unused."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QByteArray, QMimeData, QSize, Qt, Signal
from PySide6.QtGui import QColor, QDrag, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QListWidget, QListWidgetItem, QMenu

from .canvas import MIME_CELL, MIME_PHOTO
from .theme import unused_overlay

THUMB = 112
GROUP_COLORS = [QColor(c) for c in ("#1f6feb", "#d6336c", "#2b8a3e", "#e8590c", "#7048e8", "#0c8599", "#a61e4d")]
ROLE_PATH = Qt.ItemDataRole.UserRole + 1


class PhotoPool(QListWidget):
    toggleUsed = Signal(list)  # paths
    toggleFocus = Signal(object)
    removeRequested = Signal(list)
    removeUnusedRequested = Signal()
    filesDropped = Signal(list)
    removeFromCollage = Signal(int)  # cell index dragged back from the canvas

    def __init__(self, proxies, parent=None):
        super().__init__(parent)
        self.proxies = proxies
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setIconSize(QSize(THUMB, THUMB))
        self.setGridSize(QSize(THUMB + 18, THUMB + 46))
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setMovement(QListWidget.Movement.Static)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False)
        self.setWordWrap(True)
        self._items: dict[Path, QListWidgetItem] = {}
        self._state: dict[Path, tuple[bool, bool]] = {}
        self._quality: dict = {}
        self._elsewhere: dict[Path, str] = {}  # calendar: "Jan, Mär" where else a photo is used
        self._collapse = False
        proxies.ready.connect(self._on_proxy)
        self.itemDoubleClicked.connect(lambda it: self.toggleUsed.emit([it.data(ROLE_PATH)]))

    def set_photos(self, paths: list[Path], used: set[Path], focus: set[Path]) -> None:
        self.clear()
        self._items = {}
        self._state = {}
        for p in paths:
            item = QListWidgetItem(p.name)
            item.setData(ROLE_PATH, p)
            item.setToolTip(str(p))
            self.addItem(item)
            self._items[p] = item
            self._state[p] = (p in used, p in focus)
            self._update_icon(p)
        self._apply_collapse()

    def set_elsewhere(self, elsewhere: dict[Path, str]) -> None:
        """Calendar: mark photos that are already used on other pages."""
        if elsewhere == self._elsewhere:
            return
        changed = set(elsewhere) | set(self._elsewhere)
        self._elsewhere = dict(elsewhere)
        for p in changed:
            if p in self._items:
                self._update_icon(p)

    def set_quality(self, quality: dict) -> None:
        self._quality = quality
        for p in self._items:
            self._update_icon(p)
        self._apply_collapse()

    def set_collapse(self, collapse: bool) -> None:
        self._collapse = collapse
        self._apply_collapse()

    def _apply_collapse(self) -> None:
        for p, item in self._items.items():
            q = self._quality.get(p)
            item.setHidden(bool(self._collapse and q is not None and q.group is not None and not q.best_in_group))

    def update_state(self, used: set[Path], focus: set[Path]) -> None:
        for p in self._items:
            st = (p in used, p in focus)
            if self._state.get(p) != st:
                self._state[p] = st
                self._update_icon(p)

    def selected_paths(self) -> list[Path]:
        return [it.data(ROLE_PATH) for it in self.selectedItems()]

    def _on_proxy(self, path: Path) -> None:
        if path in self._items:
            self._update_icon(path)

    def _update_icon(self, path: Path) -> None:
        item = self._items[path]
        used, focus = self._state.get(path, (False, False))
        canvas = QPixmap(THUMB, THUMB)
        canvas.fill(QColor(0, 0, 0, 0))
        img: QImage | None = self.proxies.get(path)
        painter = QPainter(canvas)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if img is not None:
            scaled = img.scaled(THUMB, THUMB, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            x, y = (THUMB - scaled.width()) // 2, (THUMB - scaled.height()) // 2
            painter.drawImage(x, y, scaled)
            if not used:
                painter.fillRect(x, y, scaled.width(), scaled.height(), unused_overlay())
        else:
            painter.fillRect(8, 8, THUMB - 16, THUMB - 16, QColor("#c8c8c8"))
        # badge: used = filled green tick, unused = empty circle
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("white"), 2))
        painter.setBrush(QColor("#2e9d4f") if used else QColor(120, 120, 120, 200))
        painter.drawEllipse(THUMB - 24, THUMB - 24, 18, 18)
        if used:
            painter.drawLine(THUMB - 20, THUMB - 15, THUMB - 16, THUMB - 11)
            painter.drawLine(THUMB - 16, THUMB - 11, THUMB - 10, THUMB - 19)
        q = self._quality.get(path)
        if q is not None and q.group is not None:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(GROUP_COLORS[(q.group - 1) % len(GROUP_COLORS)])
            painter.drawRect(0, 6, 5, THUMB - 12)
        if q is not None and (q.blurry or q.dark or q.bright):
            from PySide6.QtCore import QPointF
            from PySide6.QtGui import QPolygonF

            tri = QPolygonF([QPointF(THUMB - 15, 4), QPointF(THUMB - 3, 24), QPointF(THUMB - 27, 24)])
            painter.setPen(QPen(QColor("white"), 1.5))
            painter.setBrush(QColor("#e08a00"))
            painter.drawPolygon(tri)
            painter.setPen(QColor("white"))
            painter.drawText(THUMB - 27, 9, 24, 15, Qt.AlignmentFlag.AlignCenter, "!")
        elsewhere = self._elsewhere.get(path)
        if elsewhere:  # small calendar badge: used on another page
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(30, 90, 170, 215))
            painter.drawRoundedRect(4, THUMB - 22, 18, 18, 4, 4)
            painter.setPen(QColor("white"))
            painter.drawText(4, THUMB - 22, 18, 18, Qt.AlignmentFlag.AlignCenter, "▦")
        if focus:
            painter.setBrush(QColor(0, 0, 0, 160))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(4, 4, 22, 18, 4, 4)
            painter.setPen(QColor("#ffd400"))
            painter.drawText(4, 4, 22, 18, Qt.AlignmentFlag.AlignCenter, "★")
        painter.end()
        item.setIcon(QIcon(canvas))
        text = path.name
        tip = f"{path}\n{'in der Collage' if used else 'nicht verwendet'}{' · Hauptbild' if focus else ''}"
        if elsewhere:
            text += f"\nauch: {elsewhere}"
            tip += f"\nSchon verwendet auf: {elsewhere}"
        if q is not None:
            short = [h for h in q.hints if not h.startswith("Serie")]
            if q.group is not None:
                short.append(f"Serie {q.group}{' ★' if q.best_in_group else ''}")
            if short:
                text += "\n" + ", ".join(short)
            m = q.metrics
            tip += f"\nQualität: {q.score:.0f}/100 (Schärfe {m.sharpness:.0f}, Helligkeit {m.mean:.0f})"
            if q.hints:
                tip += "\n" + "\n".join(q.hints)
        item.setText(text)
        item.setToolTip(tip)

    # drag out to the canvas ---------------------------------------
    def startDrag(self, actions) -> None:
        item = self.currentItem()
        if item is None:
            return
        paths = self.selected_paths() or [item.data(ROLE_PATH)]
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(MIME_PHOTO, QByteArray("\n".join(str(p) for p in paths).encode()))
        drag.setMimeData(mime)
        drag.setPixmap(item.icon().pixmap(72, 72))
        drag.exec(Qt.DropAction.CopyAction)

    # drop from the file manager -----------------------------------
    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls() or event.mimeData().hasFormat(MIME_CELL):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls() or event.mimeData().hasFormat(MIME_CELL):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        md = event.mimeData()
        if md.hasFormat(MIME_CELL):
            self.removeFromCollage.emit(int(bytes(md.data(MIME_CELL)).decode()))
            event.acceptProposedAction()
            return
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.filesDropped.emit(paths)
        event.acceptProposedAction()

    def contextMenuEvent(self, event) -> None:
        item = self.itemAt(event.pos())
        menu = QMenu(self)
        a_used = a_focus = a_remove = None
        if item is not None:
            paths = self.selected_paths() or [item.data(ROLE_PATH)]
            a_used = menu.addAction("In Collage verwenden / nicht verwenden")
            a_focus = menu.addAction("Als Hauptbild markieren (an/aus)")
            menu.addSeparator()
            a_remove = menu.addAction("Aus dem Projekt entfernen")
        a_unused = menu.addAction("Unbenutzte Fotos aus dem Pool entfernen …")
        chosen = menu.exec(event.globalPos())
        if chosen is None:
            return
        if chosen == a_unused:
            self.removeUnusedRequested.emit()
        elif chosen == a_used:
            self.toggleUsed.emit(paths)
        elif chosen == a_focus:
            self.toggleFocus.emit(item.data(ROLE_PATH))
        elif chosen == a_remove:
            self.removeRequested.emit(paths)
