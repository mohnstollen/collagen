"""Dialog "Ersetzen durch ähnliches Foto": the candidates large enough to tell
them apart (closed eyes, who looks where), the current photo for comparison."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QSlider,
    QVBoxLayout,
)

ROLE_PATH = Qt.ItemDataRole.UserRole
SIZE_MIN, SIZE_MAX, SIZE_DEFAULT = 140, 400, 220


def fit_screen(dlg: QDialog) -> None:
    """Not larger than the screen (1366 × 768 leaves little room)."""
    screen = dlg.screen() or (dlg.parentWidget().screen() if dlg.parentWidget() is not None else None)
    if screen is not None:
        avail = screen.availableGeometry()
        dlg.resize(min(dlg.width(), avail.width() - 40), min(dlg.height(), avail.height() - 60))


class SimilarDialog(QDialog):
    """``candidates``: photos to choose from; ``current``: the photo in the cell;
    ``label(path)``: the text under a photo. :attr:`chosen` after ``exec()``."""

    def __init__(self, current: Path, candidates: list[Path], proxies, label: Callable[[Path], str],
                 parent=None, size: int = SIZE_DEFAULT, preview: Callable[[list[Path], Path], None] | None = None):
        super().__init__(parent)
        self.setWindowTitle(f"Ähnliches Foto statt {current.name}")
        self.proxies = proxies
        self.current = current
        self.candidates = list(candidates)
        self.chosen: Path | None = None
        self._label = label
        self._preview = preview
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.now = QLabel()
        self.now.setAlignment(Qt.AlignmentFlag.AlignCenter)
        top.addWidget(self.now)
        text = QLabel(f"<b>Jetzt in der Collage:</b><br>{label(current)}<br><br>"
                      "Doppelklick oder Enter: dieses Foto einsetzen<br>Leertaste: groß anzeigen")
        text.setWordWrap(True)
        top.addWidget(text, 1)
        lay.addLayout(top)
        self.grid = QListWidget()
        self.grid.setViewMode(QListWidget.ViewMode.IconMode)
        self.grid.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.grid.setMovement(QListWidget.Movement.Static)
        self.grid.setWordWrap(True)
        self.grid.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.grid.itemActivated.connect(lambda _it: self._take())
        self.grid.itemDoubleClicked.connect(lambda _it: self._take())
        self.grid.installEventFilter(self)
        self.grid.viewport().installEventFilter(self)
        for p in self.candidates:
            item = QListWidgetItem(label(p))
            item.setData(ROLE_PATH, p)
            item.setToolTip(str(p))
            self.grid.addItem(item)
        lay.addWidget(self.grid, 1)
        bottom = QHBoxLayout()
        bottom.addWidget(QLabel("Größe"))
        self.size = QSlider(Qt.Orientation.Horizontal)
        self.size.setRange(SIZE_MIN, SIZE_MAX)
        self.size.setSingleStep(20)
        self.size.setMaximumWidth(160)
        self.size.setToolTip("Größe der Vorschaubilder (auch Strg+Mausrad)")
        self.size.valueChanged.connect(self.set_size)
        bottom.addWidget(self.size)
        bottom.addStretch(1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Einsetzen")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Abbrechen")
        buttons.accepted.connect(self._take)
        buttons.rejected.connect(self.reject)
        self.ok = buttons.button(QDialogButtonBox.StandardButton.Ok)
        bottom.addWidget(buttons)
        lay.addLayout(bottom)
        self.grid.itemSelectionChanged.connect(lambda: self.ok.setEnabled(bool(self.grid.selectedItems())))
        self.thumb = 0
        self.size.setValue(size)
        self.set_size(size)
        if self.grid.count():
            self.grid.setCurrentRow(0)
        self.grid.setFocus()
        proxies.ready.connect(self._on_proxy)
        cols = min(3, max(1, len(self.candidates)))
        rows = min(2, (len(self.candidates) + cols - 1) // cols)
        self.resize(cols * (size + 30) + 60, rows * (size + 60) + 230)
        fit_screen(self)

    def set_size(self, size: int) -> None:
        size = max(SIZE_MIN, min(SIZE_MAX, int(size)))
        if size == self.thumb:
            return
        self.thumb = size
        self.grid.setIconSize(QSize(size, size))
        self.grid.setGridSize(QSize(size + 24, size + 52))
        if self.size.value() != size:
            self.size.blockSignals(True)
            self.size.setValue(size)
            self.size.blockSignals(False)
        for i in range(self.grid.count()):
            self._update_icon(self.grid.item(i))
        self.now.setPixmap(self._pixmap(self.current, max(100, size * 2 // 3)))

    def _pixmap(self, path: Path, edge: int) -> QPixmap:
        img: QImage | None = self.proxies.get(path)
        if img is None:
            self.proxies.request(path)
            pix = QPixmap(edge, edge * 2 // 3)
            pix.fill(QColor("#c8c8c8"))
            p = QPainter(pix)
            p.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, "lädt …")
            p.end()
            return pix
        return QPixmap.fromImage(img.scaled(edge, edge, Qt.AspectRatioMode.KeepAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation))

    def _update_icon(self, item: QListWidgetItem) -> None:
        item.setIcon(QIcon(self._pixmap(item.data(ROLE_PATH), self.thumb)))

    def _on_proxy(self, path) -> None:
        path = Path(path)
        if path == self.current:
            self.now.setPixmap(self._pixmap(self.current, max(100, self.thumb * 2 // 3)))
        for i in range(self.grid.count()):
            if self.grid.item(i).data(ROLE_PATH) == path:
                self._update_icon(self.grid.item(i))

    def eventFilter(self, obj, event) -> bool:
        t = event.type()
        if (t == QEvent.Type.Wheel and obj is self.grid.viewport()
                and event.modifiers() & Qt.KeyboardModifier.ControlModifier):  # Ctrl+wheel: preview size
            self.set_size(self.thumb + (20 if event.angleDelta().y() > 0 else -20))
            return True
        if (t == QEvent.Type.KeyPress and obj is self.grid and event.key() == Qt.Key.Key_Space
                and self._preview is not None and self.grid.currentItem() is not None):
            self._preview(self.candidates, self.grid.currentItem().data(ROLE_PATH))
            return True
        return super().eventFilter(obj, event)

    def _take(self) -> None:
        item = self.grid.currentItem()
        if item is None:
            return
        self.chosen = item.data(ROLE_PATH)
        self.accept()

    def done(self, result: int) -> None:
        try:
            self.proxies.ready.disconnect(self._on_proxy)
        except (RuntimeError, TypeError):
            pass
        super().done(result)
