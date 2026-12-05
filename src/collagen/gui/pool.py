"""Photo pool side bar: all imported photos, marked as used / unused."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QByteArray, QMimeData, QSize, Qt, Signal
from PySide6.QtGui import QColor, QDrag, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QListWidget, QListWidgetItem, QMenu

from .canvas import MIME_PHOTO

THUMB = 112
ROLE_PATH = Qt.ItemDataRole.UserRole + 1


class PhotoPool(QListWidget):
    toggleUsed = Signal(list)  # paths
    toggleFocus = Signal(object)
    removeRequested = Signal(list)
    filesDropped = Signal(list)

    def __init__(self, proxies, parent=None):
        super().__init__(parent)
        self.proxies = proxies
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setIconSize(QSize(THUMB, THUMB))
        self.setGridSize(QSize(THUMB + 14, THUMB + 30))
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setMovement(QListWidget.Movement.Static)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False)
        self.setWordWrap(True)
        self.setUniformItemSizes(True)
        self._items: dict[Path, QListWidgetItem] = {}
        self._state: dict[Path, tuple[bool, bool]] = {}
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
                painter.fillRect(x, y, scaled.width(), scaled.height(), QColor(255, 255, 255, 150))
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
        if focus:
            painter.setBrush(QColor(0, 0, 0, 160))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(4, 4, 22, 18, 4, 4)
            painter.setPen(QColor("#ffd400"))
            painter.drawText(4, 4, 22, 18, Qt.AlignmentFlag.AlignCenter, "★")
        painter.end()
        item.setIcon(QIcon(canvas))
        item.setToolTip(f"{path}\n{'in der Collage' if used else 'nicht verwendet'}{' · Hauptbild' if focus else ''}")

    # drag out to the canvas ---------------------------------------
    def startDrag(self, actions) -> None:
        item = self.currentItem()
        if item is None:
            return
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(MIME_PHOTO, QByteArray(str(item.data(ROLE_PATH)).encode()))
        drag.setMimeData(mime)
        drag.setPixmap(item.icon().pixmap(72, 72))
        drag.exec(Qt.DropAction.CopyAction)

    # drop from the file manager -----------------------------------
    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.filesDropped.emit(paths)
        event.acceptProposedAction()

    def contextMenuEvent(self, event) -> None:
        item = self.itemAt(event.pos())
        if item is None:
            return
        paths = self.selected_paths() or [item.data(ROLE_PATH)]
        menu = QMenu(self)
        a_used = menu.addAction("In Collage verwenden / nicht verwenden")
        a_focus = menu.addAction("Als Hauptbild markieren (an/aus)")
        menu.addSeparator()
        a_remove = menu.addAction("Aus dem Projekt entfernen")
        chosen = menu.exec(event.globalPos())
        if chosen == a_used:
            self.toggleUsed.emit(paths)
        elif chosen == a_focus:
            self.toggleFocus.emit(item.data(ROLE_PATH))
        elif chosen == a_remove:
            self.removeRequested.emit(paths)
