"""Large view of one photo, to judge details (closed eyes, sharpness …).

Shared by the photo pool and the "Beste Fotos" window: the owner says how to
get the picture, what to write under it and which actions it offers. Arrow
keys browse, Enter runs the first action, space or Esc closes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColor, QGuiApplication, QImage, QKeySequence, QPalette, QPixmap
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout


@dataclass
class Action:
    label: str
    key: str  # e.g. "Return", "Ctrl+Return", "F"
    run: Callable[[], None]


class PhotoViewer(QDialog):
    """``load(key)``: the picture, or None while it loads (then the owner calls
    :meth:`image_ready`); ``describe(key)``: (title, text below);
    ``actions(key)``: buttons with their keys."""

    def __init__(self, parent, keys: list, index: int,
                 load: Callable[[Any], QImage | None],
                 describe: Callable[[Any], tuple[str, str]],
                 actions: Callable[[Any], list[Action]] | None = None):
        super().__init__(parent)
        self.keys = list(keys)
        self.index = max(0, min(index, len(self.keys) - 1))
        self._load, self._describe = load, describe
        self._actions = actions or (lambda _k: [])
        self._image: QImage | None = None
        self._current_actions: list[Action] = []
        self.setWindowTitle("Großansicht")
        self.setModal(False)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 6)
        self.picture = QLabel()
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.picture.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.picture.setMinimumSize(200, 150)
        self.picture.setAutoFillBackground(True)
        pal = self.picture.palette()
        pal.setColor(QPalette.ColorRole.Window, QColor(24, 24, 24))
        pal.setColor(QPalette.ColorRole.WindowText, QColor(200, 200, 200))
        self.picture.setPalette(pal)
        lay.addWidget(self.picture, 1)

        bar = QHBoxLayout()
        bar.setContentsMargins(8, 0, 8, 0)
        self.prev_btn = self._button("◀", lambda: self.step(-1), "Vorheriges Foto (Pfeil links)")
        self.next_btn = self._button("▶", lambda: self.step(1), "Nächstes Foto (Pfeil rechts)")
        for b in (self.prev_btn, self.next_btn):
            b.setMaximumWidth(44)
        self.counter = QLabel()
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.action_row = QHBoxLayout()
        bar.addWidget(self.prev_btn)
        bar.addWidget(self.counter)
        bar.addWidget(self.next_btn)
        bar.addSpacing(10)
        bar.addWidget(self.info, 1)
        bar.addLayout(self.action_row)
        bar.addWidget(self._button("Schließen", self.close, "Leertaste oder Esc"))
        lay.addLayout(bar)

        screen = (parent.screen() if parent is not None else None) or QGuiApplication.primaryScreen()
        if screen is not None:
            g = screen.availableGeometry()
            self.resize(QSize(int(g.width() * 0.8), int(g.height() * 0.85)))
        self.show_index(self.index)

    def _button(self, text: str, slot, tip: str = "") -> QPushButton:
        b = QPushButton(text)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # arrow keys and Enter belong to the viewer
        b.setAutoDefault(False)
        b.setToolTip(tip)
        b.clicked.connect(slot)
        return b

    # ----------------------------------------------------------------- browsing
    @property
    def key(self):
        return self.keys[self.index] if self.keys else None

    def step(self, delta: int) -> None:
        if self.keys:
            self.show_index(max(0, min(len(self.keys) - 1, self.index + delta)))

    def show_index(self, index: int) -> None:
        if not self.keys:
            return
        self.index = index
        self._image = self._load(self.key)
        self.refresh()

    def image_ready(self, key) -> None:
        """The owner loaded a (better) picture: show it if it is the current one."""
        if key == self.key:
            self._image = self._load(key)
            self._show_picture()

    def refresh(self) -> None:
        """Text and buttons again (e.g. after an action changed the photo's state)."""
        if self.key is None:
            return
        title, text = self._describe(self.key)
        self.setWindowTitle(f"{title} – Großansicht")
        self.info.setText(text)
        self.counter.setText(f"{self.index + 1} / {len(self.keys)}")
        self.prev_btn.setEnabled(self.index > 0)
        self.next_btn.setEnabled(self.index < len(self.keys) - 1)
        while self.action_row.count():
            w = self.action_row.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        self._current_actions = self._actions(self.key)
        for a in self._current_actions:
            self.action_row.addWidget(self._button(f"{a.label} ({_key_label(a.key)})",
                                                   lambda _c=False, a=a: self._run(a)))
        self._show_picture()

    def _run(self, action: Action) -> None:
        action.run()
        if self.isVisible():
            self.refresh()

    def _show_picture(self) -> None:
        img = self._image
        if img is None or img.isNull():
            self.picture.setPixmap(QPixmap())
            self.picture.setText("Lädt …" if img is None else "Kann nicht angezeigt werden")
            return
        dpr = self.devicePixelRatioF()
        size = self.picture.size() * dpr
        pix = QPixmap.fromImage(img.scaled(size, Qt.AspectRatioMode.KeepAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation))
        pix.setDevicePixelRatio(dpr)
        self.picture.setText("")
        self.picture.setPixmap(pix)

    # ----------------------------------------------------------------- events
    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._show_picture()

    def keyPressEvent(self, event) -> None:
        key = event.key()
        if key in (Qt.Key.Key_Left, Qt.Key.Key_Up, Qt.Key.Key_PageUp):
            self.step(-1)
        elif key in (Qt.Key.Key_Right, Qt.Key.Key_Down, Qt.Key.Key_PageDown):
            self.step(1)
        elif key == Qt.Key.Key_Home:
            self.show_index(0)
        elif key == Qt.Key.Key_End:
            self.show_index(len(self.keys) - 1)
        elif key in (Qt.Key.Key_Space, Qt.Key.Key_Escape):
            self.close()
        else:
            pressed = _normalise(QKeySequence(event.keyCombination()).toString())
            for a in self._current_actions:
                if _normalise(QKeySequence(a.key).toString()) == pressed:
                    self._run(a)
                    return
            super().keyPressEvent(event)

    def wheelEvent(self, event) -> None:  # the wheel browses, too
        self.step(-1 if event.angleDelta().y() > 0 else 1)


def _normalise(seq: str) -> str:
    return seq.replace("Enter", "Return")  # the Enter key of the number pad counts as well


def _key_label(key: str) -> str:
    return key.replace("Return", "Enter").replace("Ctrl", "Strg")
