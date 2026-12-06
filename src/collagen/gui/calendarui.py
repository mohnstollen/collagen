"""Calendar widgets: page bar above the canvas, overview of all pages, and the
"Neuer Kalender" dialog."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPainter
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
)

from ..core.calendar import PAGE_NAMES, SHORT_NAMES, Calendar, assign_folders
from .canvas import MIME_PHOTO, STATUS_COLORS
from .theme import muted_style, warn_color
from .thumbs import page_pixmap

PAGE_ICON = 78


def _decorate(pix, status: str | None, warn: bool):
    """Ampel dot (and a warning triangle) in the corner of a page preview."""
    if status is None and not warn:
        return pix
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    if status is not None:
        p.setPen(QColor(255, 255, 255))
        p.setBrush(STATUS_COLORS[status])
        p.drawEllipse(pix.width() - 15, 3, 12, 12)
    if warn:
        f = p.font()
        f.setBold(True)
        f.setPixelSize(15)
        p.setFont(f)
        p.setPen(QColor(warn_color()))
        p.drawText(4, 16, "⚠")
    p.end()
    return pix


class PageBar(QListWidget):
    """The 13 calendar pages as a row of small previews."""

    pageChosen = Signal(int)
    photosToPage = Signal(list, int)  # photos dragged from the pool onto a page

    def __init__(self, thumbs, parent=None):
        super().__init__(parent)
        self.thumbs = thumbs
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setFlow(QListWidget.Flow.LeftToRight)
        self.setWrapping(False)
        self.setMovement(QListWidget.Movement.Static)
        self.icon = PAGE_ICON
        self._apply_icon_size()
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(False)
        self.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.itemClicked.connect(lambda it: self.pageChosen.emit(self.row(it)))
        self._cal: Calendar | None = None
        self._marks: dict[int, tuple[str | None, bool]] = {}
        self.infos: dict = {}
        self.faces: dict = {}
        self._timer = QTimer(self, singleShot=True, interval=400)
        self._timer.timeout.connect(self.refresh_icons)
        thumbs.ready.connect(lambda _p: self._timer.start() if self.isVisible() else None)
        for i, name in enumerate(PAGE_NAMES):
            item = QListWidgetItem(SHORT_NAMES[i])
            item.setToolTip(name)
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
            self.addItem(item)

    def _apply_icon_size(self) -> None:
        self.setIconSize(QSize(self.icon, self.icon))
        self.setGridSize(QSize(self.icon + 12, self.icon + 26))
        self.setFixedHeight(self.icon + 34 + (12 if self.icon <= 48 else 0))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # all 13 pages should fit without scrolling where possible
        icon = max(44, min(PAGE_ICON, (self.viewport().width() - 10) // len(PAGE_NAMES) - 14))
        if icon != self.icon:
            self.icon = icon
            self._apply_icon_size()
            self._timer.start()

    def set_calendar(self, cal: Calendar, marks: dict[int, tuple[str | None, bool]]) -> None:
        self._cal, self._marks = cal, marks
        self.blockSignals(True)
        self.setCurrentRow(cal.current)
        self.blockSignals(False)
        for i, page in enumerate(cal.pages):
            n = len(page.cells)
            item = self.item(i)
            item.setText(f"{SHORT_NAMES[i]} · {n}" if n else SHORT_NAMES[i])
            status, warn = marks.get(i, (None, False))
            tip = PAGE_NAMES[i] + (f" – {n} Fotos" if n else " – noch leer")
            if warn:
                tip += "\n⚠ enthält Fotos, die auch auf anderen Seiten vorkommen"
            item.setToolTip(tip)
        self.refresh_icons()

    def refresh_icons(self) -> None:
        if self._cal is None:
            return
        for i, page in enumerate(self._cal.pages):
            status, warn = self._marks.get(i, (None, False))
            pix = _decorate(page_pixmap(page, self.thumbs, self.icon, self.infos, self.faces), status, warn)
            self.item(i).setIcon(QIcon(pix))

    # drops from the pool ------------------------------------------
    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasFormat(MIME_PHOTO):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:
        item = self.itemAt(event.position().toPoint())
        if event.mimeData().hasFormat(MIME_PHOTO) and item is not None and self.row(item) != self.currentRow():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event) -> None:
        item = self.itemAt(event.position().toPoint())
        if item is None or not event.mimeData().hasFormat(MIME_PHOTO):
            event.ignore()
            return
        raw = bytes(event.mimeData().data(MIME_PHOTO)).decode()
        paths = [Path(s) for s in raw.splitlines() if s]
        event.acceptProposedAction()
        self.photosToPage.emit(paths, self.row(item))


class OverviewDialog(QDialog):
    """All pages side by side, to check that the calendar looks consistent."""

    SIZE = 230

    def __init__(self, cal: Calendar, thumbs, marks, parent=None, infos: dict | None = None, faces: dict | None = None):
        super().__init__(parent)
        self.setWindowTitle("Gesamtvorschau – Kalender")
        self.cal, self.thumbs, self.marks = cal, thumbs, marks
        self.infos, self.faces = infos or {}, faces or {}
        self.chosen = -1
        lay = QVBoxLayout(self)
        self.list = QListWidget()
        self.list.setViewMode(QListWidget.ViewMode.IconMode)
        self.list.setMovement(QListWidget.Movement.Static)
        self.list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.list.setIconSize(QSize(self.SIZE, self.SIZE))
        self.list.setGridSize(QSize(self.SIZE + 16, self.SIZE + 34))
        self.list.setSpacing(4)
        self.list.itemDoubleClicked.connect(self._choose)
        lay.addWidget(self.list, 1)
        hint = QLabel("Doppelklick öffnet die Seite. ⚠ = Foto kommt auf mehreren Seiten vor.")
        hint.setStyleSheet(muted_style())
        lay.addWidget(hint)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.button(QDialogButtonBox.StandardButton.Close).setText("Schließen")
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        for i, name in enumerate(PAGE_NAMES):
            n = len(cal.pages[i].cells)
            item = QListWidgetItem(f"{name} ({n})" if n else f"{name} (leer)")
            self.list.addItem(item)
        self._timer = QTimer(self, singleShot=True, interval=300)
        self._timer.timeout.connect(self.refresh_icons)
        thumbs.ready.connect(self._on_ready)
        self.refresh_icons()
        self.resize(5 * (self.SIZE + 16) + 60, 3 * (self.SIZE + 34) + 90)

    def _on_ready(self, _p) -> None:
        try:
            self._timer.start()
        except RuntimeError:  # dialog already gone
            pass

    def refresh_icons(self) -> None:
        for i, page in enumerate(self.cal.pages):
            status, warn = self.marks.get(i, (None, False))
            pix = _decorate(page_pixmap(page, self.thumbs, self.SIZE, self.infos, self.faces), status, warn)
            self.list.item(i).setIcon(QIcon(pix))

    def _choose(self, item: QListWidgetItem) -> None:
        self.chosen = self.list.row(item)
        self.accept()


class NewCalendarDialog(QDialog):
    """Choose the main folder and how photos are assigned to the pages."""

    def __init__(self, start_dir: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Neuer Kalender")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        intro = QLabel(
            "Ein Kalender besteht aus 13 Collagen: Deckblatt und Januar bis Dezember. "
            "Format und Gestaltung gelten für alle Seiten, das Layout wählst du pro Seite."
        )
        intro.setWordWrap(True)
        lay.addWidget(intro)

        form = QFormLayout()
        self.folder = QLineEdit()
        self.folder.setPlaceholderText("leer lassen für einen leeren Kalender")
        browse = QPushButton("Wählen …")
        browse.clicked.connect(lambda: self._browse(start_dir))
        row = QHBoxLayout()
        row.addWidget(self.folder, 1)
        row.addWidget(browse)
        form.addRow("Hauptordner", row)
        lay.addLayout(form)

        self.by_folders = QRadioButton("Ein Unterordner pro Seite (00_Deckblatt, 01_Januar, Februar …)")
        self.by_date = QRadioButton("Nach Aufnahmedatum (alle Fotos im Ordner und darunter)")
        self.by_shared = QRadioButton("Gemeinsamer Fotopool (alle Fotos auf jeder Seite zur Auswahl)")
        self.by_folders.setChecked(True)
        group = QButtonGroup(self)
        group.addButton(self.by_folders)
        group.addButton(self.by_date)
        group.addButton(self.by_shared)
        lay.addWidget(self.by_folders)
        lay.addWidget(self.by_date)
        lay.addWidget(self.by_shared)
        self._auto_shared = True  # pick the shared pool when the folder has no month folders
        yrow = QHBoxLayout()
        yrow.addSpacing(24)
        yrow.addWidget(QLabel("nur Fotos aus dem Jahr"))
        self.year = QSpinBox()
        self.year.setRange(0, 2100)
        self.year.setSpecialValueText("alle Jahre")
        self.year.setValue(0)
        yrow.addWidget(self.year)
        yrow.addStretch()
        lay.addLayout(yrow)
        self.use = QCheckBox("Fotos gleich in die Collagen übernehmen (sonst nur in den Fotopool)")
        lay.addWidget(self.use)
        self.preview = QLabel("")
        self.preview.setWordWrap(True)
        self.preview.setStyleSheet(muted_style())
        lay.addWidget(self.preview)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Kalender anlegen")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Abbrechen")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.folder.textChanged.connect(self._on_folder)
        self.by_folders.toggled.connect(self._update)
        self.by_date.toggled.connect(self._update)
        group.buttonClicked.connect(lambda _b: setattr(self, "_auto_shared", False))
        self._update()

    def _browse(self, start: str) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Hauptordner des Kalenders", self.folder.text() or start)
        if folder:
            self.folder.setText(folder)

    def _on_folder(self, *_):
        path = self.root()
        if self._auto_shared and path is not None and path.is_dir():
            (self.by_folders if assign_folders(path) else self.by_shared).setChecked(True)
        self._update()

    def _update(self, *_):
        self.year.setEnabled(self.by_date.isChecked())
        path = self.root()
        if path is None:
            self.preview.setText("Ohne Ordner entsteht ein leerer Kalender; jeder Seite kannst du später "
                                 "mit „Ordner öffnen“ einen Ordner zuweisen.")
            return
        if not path.is_dir():
            self.preview.setText("Ordner nicht gefunden.")
            return
        if self.by_folders.isChecked():
            found = assign_folders(path)
            if found:
                self.preview.setText("Gefunden: " + ", ".join(f"{PAGE_NAMES[i]} ({found[i].name})" for i in sorted(found)))
            else:
                self.preview.setText("Keine passenden Unterordner gefunden. Benenne sie z. B. "
                                     "„00_Deckblatt“, „01_Januar“ … oder wähle „Nach Aufnahmedatum“.")
        elif self.by_date.isChecked():
            self.preview.setText("Fotos ohne Aufnahmedatum landen im Fotopool des Deckblatts.")
        else:
            self.preview.setText("Alle Fotos des Ordners stehen auf jeder Seite im Fotopool; du ziehst pro Seite "
                                 "die passenden in die Collage. Schon verwendete Fotos sind markiert.")

    def root(self) -> Path | None:
        text = self.folder.text().strip()
        return Path(text).expanduser() if text else None

    def mode(self) -> str:
        if self.by_shared.isChecked():
            return "shared"
        return "folders" if self.by_folders.isChecked() else "date"
