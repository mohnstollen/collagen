"""Tab "Beste Fotos" of the left side bar: browse the photo archive analysed on
the NAS by year, month or folder, best and most varied photos first, filter by
AI grade and category, search for what is on the photos ("Trabi"), and drag
photos straight onto the collage."""

from __future__ import annotations

import html
import threading
from pathlib import Path

from PySide6.QtCore import QEvent, QMimeData, QObject, QRunnable, QSize, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QIcon, QImage, QImageReader, QPixmap, QValidator
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QSplitter,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core import places, search
from ..core.archive import FACE_FILTERS, MONTHS, SHAPE_FILTERS, Archive, Choice, Entry, face_kinds

THUMB = 220  # edge of the loaded previews = largest shown size
THUMB_MIN, THUMB_DEFAULT = 100, 140
ROLE_REL = Qt.ItemDataRole.UserRole
ROLE_FOLDER = Qt.ItemDataRole.UserRole + 1  # folder path (folder items only)
ROLE_SCOPE = Qt.ItemDataRole.UserRole + 2  # key: "f:<folder>", "m:2026-10", "y:2026"
ROLE_FOLDERS = Qt.ItemDataRole.UserRole + 3  # folders the item stands for
GRADE_OFF = 30  # slider value meaning "no minimum"; value / 10 = AI grade
COUNT_MAX = 500  # "Beste zeigen": above this comes "alle"


class CountBox(QSpinBox):
    """How many photos to show: 3 … COUNT_MAX, and one step above that "alle"."""

    ALL = COUNT_MAX + 1

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setRange(3, self.ALL)

    def limit(self) -> int | None:
        """The number to show, None for all."""
        return None if self.value() >= self.ALL else self.value()

    def textFromValue(self, value: int) -> str:
        return "alle" if value >= self.ALL else str(value)

    def valueFromText(self, text: str) -> int:
        text = text.strip()
        return self.ALL if not text[:1].isdigit() else int(text)

    def validate(self, text: str, pos: int):
        t = text.strip().lower()
        if t and not t[:1].isdigit():
            state = (QValidator.State.Acceptable if t == "alle" else
                     QValidator.State.Intermediate if "alle".startswith(t) else QValidator.State.Invalid)
            return state, text, pos
        return super().validate(text, pos)


class _Loaded(QObject):
    done = Signal(str, QImage)


class _Download(QObject):
    progress = Signal(int, int)
    finished = Signal(str)  # error message, "" when done


class _ThumbJob(QRunnable):
    def __init__(self, signals: _Loaded, rel: str, path: Path, edge: int = THUMB):
        super().__init__()
        self.signals, self.rel, self.path, self.edge = signals, rel, path, edge

    def run(self) -> None:
        reader = QImageReader(str(self.path))
        reader.setAutoTransform(True)
        size = reader.size()
        if size.isValid() and max(size.width(), size.height()) > self.edge:
            size.scale(self.edge, self.edge, Qt.AspectRatioMode.KeepAspectRatio)
            reader.setScaledSize(size)
        img = reader.read()
        try:
            self.signals.done.emit(self.rel, img)
        except RuntimeError:  # window closed meanwhile
            pass


class PhotoGrid(QListWidget):
    """Previews; dragging gives the original files (to the pool or the collage).

    Its own keys (space, F, H, S, O, Enter) only count while the grid has the
    focus: in the main window F and H also mean something for the collage."""

    keyAction = Signal(str)
    thumbSizeChanged = Signal(int)  # Ctrl+wheel
    KEYS = {Qt.Key.Key_Space: "preview", Qt.Key.Key_F: "favourite", Qt.Key.Key_H: "hide",
            Qt.Key.Key_S: "similar", Qt.Key.Key_O: "shape", Qt.Key.Key_Return: "add", Qt.Key.Key_Enter: "add"}

    def __init__(self, archive: Archive, parent=None, thumb: int = THUMB_DEFAULT):
        super().__init__(parent)
        self.archive = archive
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setMovement(QListWidget.Movement.Static)
        self.setWordWrap(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.thumb = 0
        self.set_thumb_size(thumb)

    def set_thumb_size(self, size: int) -> None:
        size = max(THUMB_MIN, min(THUMB, int(size)))
        if size == self.thumb:
            return
        self.thumb = size
        self.setIconSize(QSize(size, size))
        self.setGridSize(QSize(size + 16, size + 54))
        for i in range(self.count()):
            self.item(i).setSizeHint(self.item_size())

    def item_size(self) -> QSize:
        return QSize(self.thumb + 12, self.thumb + 50)  # room for two lines under every photo

    def wheelEvent(self, event) -> None:
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:  # Ctrl+wheel: preview size
            self.set_thumb_size(self.thumb + (20 if event.angleDelta().y() > 0 else -20))
            self.thumbSizeChanged.emit(self.thumb)
            event.accept()
            return
        super().wheelEvent(event)

    def _own_key(self, event) -> str | None:
        mods = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        return self.KEYS.get(event.key()) if mods == Qt.KeyboardModifier.NoModifier else None

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.ShortcutOverride and self._own_key(event):
            event.accept()  # the grid's key, not the main window's shortcut
            return True
        return super().event(event)

    def keyPressEvent(self, event) -> None:
        action = self._own_key(event)
        if action:
            self.keyAction.emit(action)
            return
        super().keyPressEvent(event)

    def mimeData(self, items):
        md = QMimeData()
        md.setUrls([QUrl.fromLocalFile(str(self.archive.path_of(it.data(ROLE_REL)))) for it in items])
        return md

    def selected_rels(self) -> list[str]:
        return [it.data(ROLE_REL) for it in self.selectedItems()]


class ArchivePanel(QWidget):
    """The "Beste Fotos" tab of the left side bar, narrow enough for a small
    screen: the tree of years, months and folders folds away, the filters too.
    ``addRequested(paths)`` puts photos into the pool,
    ``openFolderRequested(path)`` opens a whole folder."""

    addRequested = Signal(list)
    openFolderRequested = Signal(object)
    thumbSizeChanged = Signal(int)

    def __init__(self, archive: Archive, parent=None, count: int = 12, thumb: int = THUMB_DEFAULT):
        super().__init__(parent)
        self.archive = archive
        self._thumbs: dict[str, QImage] = {}
        self._items: dict[str, QListWidgetItem] = {}
        self._pending: set[str] = set()
        self._entries: list[Entry] = []
        self._cache: dict[str, list[Entry]] = {}  # scope key -> entries (until the next reload)
        self._emb_cache: dict[str, dict] = {}  # scope key -> {rel: embedding}
        self._rel_cache: dict[tuple, dict[str, float]] = {}  # (scope, text, examples) -> {rel: relevance}
        self._relevance_now: dict[str, float] = {}
        self._searched = ""  # the search text in effect
        self._clip_text = ""  # the part of it searched in the photos (without a place name)
        self._place: tuple[str, set[str]] | None = None  # place name in the search text, photos taken there
        self._place_cache: dict[str, tuple[dict, dict]] = {}  # scope -> ({rel: place key}, lookup table)
        self._examples: list[str] = []  # example photos of "find similar"
        self._example_vec = None  # their mean embedding (kept when the scope changes)
        self._search_problem = ""
        self._download: _Download | None = None
        self._choice: Choice | None = None
        self._used: dict[str, str] = {}  # rel -> where it is used already ("" = in this collage)
        self._generation = -1  # archive state shown
        self._scope_text = ""
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(4)  # reading over the network: a few at a time
        self._loaded = _Loaded(self)
        self._loaded.done.connect(self._on_thumb)
        self._big_loaded = _Loaded(self)  # previews for the large view
        self._big_loaded.done.connect(self._on_big)
        self._big: dict[str, QImage] = {}
        self._big_pending: set[str] = set()
        self._viewer = None
        self._placeholder = QPixmap(THUMB, THUMB * 2 // 3)
        self._placeholder.fill(Qt.GlobalColor.lightGray)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(4)

        # where: year, month or folder – the button shows it and folds the tree
        top = QHBoxLayout()
        self.scope_btn = QToolButton()
        self.scope_btn.setCheckable(True)
        self.scope_btn.setChecked(True)
        self.scope_btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.scope_btn.setToolTip("Jahr, Monat oder Ordner wählen. Der Baum klappt ein, damit die Fotos Platz haben: "
                                  "Doppelklick oder Enter auf einen Eintrag wählt ihn und klappt ein.")
        self.scope_btn.toggled.connect(self._show_tree)
        top.addWidget(self.scope_btn, 1)
        self.refresh_btn = QToolButton()
        self.refresh_btn.setText("⟳")
        self.refresh_btn.setToolTip("Neuen Stand der Analyse vom NAS holen")
        self.refresh_btn.clicked.connect(lambda: self.reload(force=True))
        top.addWidget(self.refresh_btn)
        lay.addLayout(top)

        self.tree_box = QWidget()
        tl = QVBoxLayout(self.tree_box)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(3)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Ordner suchen, z. B. Radtour, Oktober 2025, 26-07")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._apply_filter)
        tl.addWidget(self.filter)
        self._unfiltered_expanded: set[str] | None = None  # tree state before the folder filter
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Jahr / Monat / Ordner", "Fotos"])
        self.tree.headerItem().setToolTip(1, "Anzahl der analysierten Fotos")
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.currentItemChanged.connect(lambda cur, _prev: self._show_scope(cur))
        self.tree.itemDoubleClicked.connect(lambda _it, _c: self.fold_tree())
        self.tree.installEventFilter(self)  # Enter / Esc: chosen, fold the tree
        tl.addWidget(self.tree, 1)
        self.state = QLabel()
        self.state.setWordWrap(True)
        self.state.setStyleSheet("color: palette(placeholder-text); font-size: 9pt")
        tl.addWidget(self.state)

        body = QWidget()
        rl = QVBoxLayout(body)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(4)
        bar = QHBoxLayout()  # free-text search in what the AI saw on the photos
        self.example_label = QLabel()
        self.example_label.setStyleSheet("font-weight: bold")
        bar.addWidget(self.example_label)
        self.example_clear = QToolButton()
        self.example_clear.setText("✕")
        self.example_clear.setAutoRaise(True)
        self.example_clear.setToolTip("Nicht mehr nach ähnlichen Fotos suchen")
        self.example_clear.clicked.connect(lambda: self.find_similar([]))
        bar.addWidget(self.example_clear)
        self.example_label.hide()
        self.example_clear.hide()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Im Bild suchen: Trabi, Kuchen, Dresden …")
        self.search.setClearButtonEnabled(True)
        self.search.setToolTip("Sucht nach dem, was auf den Fotos zu sehen ist (Deutsch oder Englisch, ein Wort "
                               "oder ein kurzer Satz) – im gewählten Ordner, Monat oder Jahr. Die passendsten "
                               "Fotos stehen vorne; die Filter gelten weiter.\n"
                               "Seltene Wörter und Spitznamen kennt das Modell kaum – dann beschreiben: "
                               "„Trabant Auto“ oder „altes DDR-Auto“ statt „Trabi“.\n"
                               "Ortsnamen suchen nach dem Aufnahmeort (aus den GPS-Daten): „Dresden“, „Sachsen“, "
                               "„Kuchen in Dresden“. In Anführungszeichen („\"Essen\"“) wird nur im Bild gesucht.")
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(600)
        self._search_timer.timeout.connect(self._search_now)
        self.search.textChanged.connect(lambda _t: self._search_timer.start())
        self.search.returnPressed.connect(self._search_now)
        bar.addWidget(self.search, 1)
        rl.addLayout(bar)
        self.search_dl = QPushButton(f"Suchmodell laden ({search.DOWNLOAD_SIZE / 1e6:.0f} MB)")
        self.search_dl.setToolTip("Einmalig: das mehrsprachige Sprachmodell für die Suche (Apache-2.0) "
                                  "aus dem Internet laden")
        self.search_dl.clicked.connect(self._download_model)
        self.search_dl.hide()
        rl.addWidget(self.search_dl)

        # filters: folded away, a line says which ones are in effect
        bar = QHBoxLayout()
        self.filter_btn = QToolButton()
        self.filter_btn.setText("Filter")
        self.filter_btn.setCheckable(True)
        self.filter_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.filter_btn.setArrowType(Qt.ArrowType.RightArrow)
        self.filter_btn.setAutoRaise(True)
        self.filter_btn.setToolTip("Filter zeigen: Anzahl, KI-Note, Kategorie, Gesichter, Format …")
        self.filter_btn.toggled.connect(self._show_filters)
        bar.addWidget(self.filter_btn)
        self.filter_info = QLabel()
        self.filter_info.setStyleSheet("color: palette(placeholder-text)")
        self.filter_info.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        bar.addWidget(self.filter_info, 1)
        rl.addLayout(bar)

        self.filter_box = QWidget()
        form = QFormLayout(self.filter_box)
        form.setContentsMargins(4, 0, 0, 0)
        form.setVerticalSpacing(3)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.count = CountBox()
        self.count.setValue(count)
        self.count.setToolTip(f"Wie viele der besten Fotos höchstens angezeigt werden – über {COUNT_MAX} (oder "
                              "„alle“ eintippen): alle Fotos. Für wirklich alle außerdem bei „Auch“ Screenshots "
                              "und Ausgeblendete ankreuzen.")
        self.count.valueChanged.connect(lambda _v: self._fill())
        form.addRow("Beste zeigen", self.count)
        row = QHBoxLayout()
        self.grade = QSlider(Qt.Orientation.Horizontal)
        self.grade.setRange(GRADE_OFF, 80)
        self.grade.setValue(GRADE_OFF)
        self.grade.setTracking(False)  # filter on release; the label follows while dragging
        self.grade.setToolTip("Nur Fotos, die die KI mindestens so gut bewertet (1–10, über alle Ordner "
                              "vergleichbar). Ganz links: alle Fotos.")
        self.grade.sliderMoved.connect(self._show_grade)
        self.grade.valueChanged.connect(lambda v: (self._show_grade(v), self._fill()))
        row.addWidget(self.grade, 1)
        self.grade_label = QLabel()
        self.grade_label.setMinimumWidth(32)
        row.addWidget(self.grade_label)
        form.addRow("KI-Note ab", row)

        def combo(tip: str) -> QComboBox:
            c = QComboBox()
            c.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            c.setMinimumContentsLength(8)
            c.setToolTip(tip)
            return c

        self.tag = combo("Nur eine Kategorie (von der KI erkannt)")
        self.tag.currentIndexChanged.connect(lambda _i: self._fill())
        form.addRow("Kategorie", self.tag)
        self.faces = combo("Nach Gesichtern filtern (aus der Gesichtserkennung der Analyse). Kleine Gesichter "
                           "weit im Hintergrund zählen nicht als „mit Gesichtern“.")
        for key, label in FACE_FILTERS:
            self.faces.addItem(label, key)
        self.faces.currentIndexChanged.connect(lambda _i: self._fill())
        form.addRow("Gesichter", self.faces)
        self.shape = combo("Nur Hochformat- oder nur Querformat-Fotos zeigen (Taste O wechselt) – passend zu "
                           "den Feldern der Collage. Quadratische Fotos zählen zu keinem von beiden.")
        for key, label in SHAPE_FILTERS:
            self.shape.addItem(label, key)
        self.shape.currentIndexChanged.connect(lambda _i: self._fill())
        form.addRow("Format", self.shape)
        self.strict = combo("Wie sicher ein Foto zur Suche passen muss. Bei „Normal“ und „Eng“ muss ein Foto "
                            "außerdem fast so gut passen wie die besten Treffer – sucht man „Mercedes“ zwischen "
                            "lauter Autos, passt jedes Auto ein bisschen.")
        for lv in search.LEVELS:
            self.strict.addItem(lv.label.split(" – ")[0], lv.key)
            self.strict.setItemData(self.strict.count() - 1, lv.label, Qt.ItemDataRole.ToolTipRole)
        self.strict.setCurrentIndex(self.strict.findData(search.DEFAULT_LEVEL))
        self.strict.currentIndexChanged.connect(lambda _i: self._fill() if self._searching() else None)
        form.addRow("Suchtreffer", self.strict)
        row = QHBoxLayout()
        self.show_junk = QCheckBox("Screenshots && Co.")
        self.show_junk.setToolTip("Auch Screenshots, Dokumente, Kassenzettel, Fotos von Displays und "
                                  "versehentliche Fotos zeigen")
        self.show_junk.toggled.connect(lambda _v: self._fill())
        row.addWidget(self.show_junk)
        self.show_hidden = QCheckBox("Ausgeblendete")
        self.show_hidden.setToolTip("Auch selbst ausgeblendete Fotos zeigen")
        self.show_hidden.toggled.connect(lambda _v: self._fill())
        row.addWidget(self.show_hidden)
        row.addStretch(1)
        form.addRow("Auch", row)
        self.thumb_size = QSlider(Qt.Orientation.Horizontal)
        self.thumb_size.setRange(THUMB_MIN, THUMB)
        self.thumb_size.setSingleStep(20)
        self.thumb_size.setPageStep(40)
        self.thumb_size.setToolTip("Größe der Vorschaubilder (auch Strg+Mausrad über den Fotos)")
        form.addRow("Vorschau", self.thumb_size)
        self.filter_box.hide()
        rl.addWidget(self.filter_box)

        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setStyleSheet("color: palette(placeholder-text)")
        rl.addWidget(self.summary)
        self.grid = PhotoGrid(archive, thumb=thumb)
        self.grid.setToolTip("")
        self.grid.itemDoubleClicked.connect(lambda it: self.addRequested.emit([archive.path_of(it.data(ROLE_REL))]))
        self.grid.itemSelectionChanged.connect(self._update_buttons)
        self.grid.keyAction.connect(self._key_action)
        self.grid.thumbSizeChanged.connect(self._grid_thumb_changed)
        self.thumb_size.setValue(self.grid.thumb)
        self.thumb_size.valueChanged.connect(self.set_thumb_size)
        rl.addWidget(self.grid, 1)
        hint = QLabel("Auf die Collage ziehen · Doppelklick: in den Pool · Leertaste: groß")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: palette(placeholder-text); font-size: 9pt")
        hint.setToolTip("Reihenfolge: beste und abwechslungsreichste zuerst, eigene Favoriten ganz vorne; bei einem "
                        "Monat oder Jahr über alle Ordner verteilt; bei einer Suche die passendsten zuerst. "
                        "✓ vor dem Namen: schon in einer Collage verwendet.\n\n"
                        "Tasten: Enter in den Fotopool · Leertaste groß · F Favorit · H ausblenden · "
                        "S ähnliche suchen · O Hoch-/Querformat · Strg+Mausrad Vorschaugröße")
        rl.addWidget(hint)

        self.big_btn = QPushButton("Groß")
        self.big_btn.setToolTip("Das Foto groß zeigen, um Details zu sehen (Leertaste); Pfeiltasten blättern, "
                                "Enter legt es in den Fotopool")
        self.big_btn.clicked.connect(lambda: self.show_preview())
        self.similar_btn = QPushButton("Ähnliche")
        self.similar_btn.setToolTip("Fotos suchen, auf denen etwas Ähnliches zu sehen ist wie auf den ausgewählten "
                                    "(Taste S) – im gewählten Ordner, Monat oder Jahr; oben ein anderes Jahr "
                                    "wählen, um dort weiterzusuchen. Mehrere Beispielfotos treffen besser; ein "
                                    "Suchtext dazu („Trabant“) hilft zusätzlich.")
        self.similar_btn.clicked.connect(lambda: self.find_similar(self.grid.selected_rels()))
        self.fav_btn = QPushButton("★")
        self.fav_btn.setToolTip("Favoriten stehen immer vorne (Taste F)")
        self.fav_btn.clicked.connect(lambda: self._mark(1))
        self.hide_btn = QPushButton("Ausblenden")
        self.hide_btn.setToolTip("Dieses Foto nicht mehr vorschlagen (Taste H)")
        self.hide_btn.clicked.connect(lambda: self._mark(-1))
        self.add_btn = QPushButton("In den Pool")
        self.add_btn.setToolTip("Die ausgewählten Fotos in den Fotopool legen (Enter, Doppelklick)")
        self.add_btn.clicked.connect(lambda: self._add(self.grid.selected_rels()))
        self.add_all_btn = QPushButton("Alle in den Pool")
        self.add_all_btn.setToolTip("Alle angezeigten Fotos in den Fotopool legen")
        self.add_all_btn.clicked.connect(lambda: self._add([e.rel for e in self._entries]))
        self.open_btn = QPushButton("Ordner öffnen")
        self.open_btn.clicked.connect(self._open_folder)
        for buttons in ((self.big_btn, self.similar_btn, self.fav_btn, self.hide_btn),
                        (self.add_btn, self.add_all_btn, self.open_btn)):
            row = QHBoxLayout()
            row.setSpacing(3)
            for b in buttons:
                b.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
                b.setMinimumWidth(b.fontMetrics().horizontalAdvance(b.text()) + 14)
                if b is self.fav_btn:
                    b.setFixedWidth(max(32, b.minimumWidth()))
                row.addWidget(b, 0 if b is self.fav_btn else 1)
            rl.addLayout(row)

        self.split = QSplitter(Qt.Orientation.Vertical)
        self.split.addWidget(self.tree_box)
        self.split.addWidget(body)
        self.split.setCollapsible(1, False)
        self.split.setStretchFactor(1, 1)
        self.split.setSizes([230, 470])
        lay.addWidget(self.split, 1)
        self._show_grade(self.grade.value())
        self.reload()

    # ------------------------------------------------------------------ tree
    def reload(self, force: bool = False) -> None:
        """Show the archive again; ``force``: fetch a newer state from the NAS
        (in the background – the window shows it as soon as it is there)."""
        if force:
            self.archive.refresh(force=True, wait=False)
            self._await_copy(self.archive.generation)
        self._generation = self.archive.generation
        self._cache.clear()
        self._emb_cache.clear()
        self._place_cache.clear()
        self._rel_cache.clear()
        current = self.current_scope()
        folders = self.archive.folders()
        any_ai = any(f.rated for f in folders)
        self.tree.blockSignals(True)
        self.tree.clear()
        items: dict[str, QTreeWidgetItem] = {}

        def node(parent, key: str, text: str) -> QTreeWidgetItem:
            it = items.get(key)
            if it is None:
                it = QTreeWidgetItem(parent, [text, "0"])
                it.setData(0, ROLE_SCOPE, key)
                it.setData(0, ROLE_FOLDERS, [])
                it.setTextAlignment(1, Qt.AlignmentFlag.AlignRight)
                items[key] = it
            return it

        # newest first: years, months and folders in descending order
        for f in sorted(folders, key=lambda f: f.folder, reverse=True):
            top, _, rest = f.folder.partition("/")
            chain = []
            if rest:
                year = node(self.tree, f"y:{top}", top)
                chain.append(year)
                parent = year
                ym = f.month
                if ym is not None and str(ym[0]) == top:
                    month = node(year, f"m:{ym[0]}-{ym[1]:02d}", MONTHS[ym[1] - 1])
                    month.setToolTip(0, f"{MONTHS[ym[1] - 1]} {ym[0]}: die besten Fotos aus allen Ordnern des Monats")
                    chain.append(month)
                    parent = month
                label = rest
            else:
                parent, label = self.tree, f.folder or "(Hauptordner)"
            item = QTreeWidgetItem(parent, [label, str(f.photos)])
            item.setData(0, ROLE_FOLDER, f.folder)
            item.setData(0, ROLE_SCOPE, f"f:{f.folder}")
            item.setData(0, ROLE_FOLDERS, [f.folder])
            item.setTextAlignment(1, Qt.AlignmentFlag.AlignRight)
            tip = [f.folder, f"{f.photos} Fotos"]
            if f.first and f.last:
                tip[1] += ", " + (f"{f.first:%d.%m.%Y}" if f.first.date() == f.last.date()
                                  else f"{f.first:%d.%m.} – {f.last:%d.%m.%Y}")
            if any_ai and f.rated < f.photos:
                # not (completely) rated by the AI yet: shown in grey
                item.setForeground(0, self.palette().placeholderText())
                tip.append("noch ohne KI-Bewertung" if f.rated == 0 else f"KI-Bewertung: {f.rated} von {f.photos}")
            item.setToolTip(0, "\n".join(tip))
            for c in chain:
                c.setText(1, str(int(c.text(1)) + f.photos))
                c.setData(0, ROLE_FOLDERS, c.data(0, ROLE_FOLDERS) + [f.folder])
            items[f"f:{f.folder}"] = item
        for key, it in items.items():
            if key.startswith("y:"):
                it.setToolTip(0, f"{it.text(0)}: die besten Fotos des ganzen Jahres")
        years = [k for k in items if k.startswith("y:")]
        if years:
            newest = items[max(years)]
            newest.setExpanded(True)
            if newest.childCount():
                newest.child(0).setExpanded(True)
        self.tree.blockSignals(False)

        total = sum(f.photos for f in folders)
        pub = self.archive.published()
        st = self.archive.status()
        text = f"{total} Fotos in {len(folders)} Ordnern analysiert"
        rated = sum(f.rated for f in folders)
        if rated:
            text += f", {'alle' if rated >= total else rated} mit KI bewertet"
        located = self.archive.place_count()
        if located:
            text += f", {located} mit Aufnahmeort"
        if pub:
            text += f" · Stand {pub:%d.%m.%Y %H:%M}"
        if st.get("zustand") == "läuft":
            text += f" · Das NAS analysiert gerade: {st.get('meldung', '')}"
        if not folders:
            text = ("Noch keine Ergebnisse. Die Analyse auf dem NAS läuft vielleicht noch – "
                    "Zwischenstände erscheinen etwa alle 15 Minuten.")
        if self.archive.copying():
            text += " · Hole den neuen Stand vom NAS …"
        self.state.setText(text)
        self._apply_filter(self.filter.text())
        select = items.get(current) if current else None
        if select is None and folders:
            select = self.tree.topLevelItem(0)
            while select is not None and select.childCount():  # the newest folder
                select = select.child(0)
        if select is not None:
            self.tree.setCurrentItem(select)
            self._show_scope(select)
        else:
            self._show_scope(None)

    def _await_copy(self, before: int) -> None:
        """Reload when the background copy of a newer snapshot is done."""
        if self.archive.copying():
            QTimer.singleShot(500, lambda: self._await_copy(before))
        elif self.archive.generation != before and self.isVisible():
            self.reload()  # hidden (the pool tab is shown): reloads when it is shown again

    def current_scope(self) -> str | None:
        item = self.tree.currentItem() if hasattr(self, "tree") else None
        return item.data(0, ROLE_SCOPE) if item is not None else None

    def current_folder(self) -> str | None:
        """The selected folder (None for a month or year)."""
        item = self.tree.currentItem() if hasattr(self, "tree") else None
        return item.data(0, ROLE_FOLDER) if item is not None else None

    def _apply_filter(self, text: str) -> None:
        """Folder filter: every word must appear in the folder or in its month or
        year ("Oktober 2025", "2025 Radtour"); case, accents and "ß" do not matter.
        Clearing the filter folds the tree back to how it was before."""
        words = places.fold(text).split()
        if words and self._unfiltered_expanded is None:
            self._unfiltered_expanded = {s for it in self._tree_items() if it.isExpanded()
                                         if (s := it.data(0, ROLE_SCOPE))}

        def visit(item: QTreeWidgetItem, context: str, inherited: bool) -> bool:
            context += " " + places.fold(f"{item.text(0)} {item.data(0, ROLE_FOLDER) or ''}")
            own = all(w in context for w in words)
            if item.childCount() == 0:
                hit = own or inherited
                item.setHidden(not hit)
                return hit
            any_child = False
            for j in range(item.childCount()):
                any_child |= visit(item.child(j), context, inherited or (own and bool(words)))
            item.setHidden(not (any_child or own))
            if words and any_child:
                item.setExpanded(True)
            return any_child or own

        for i in range(self.tree.topLevelItemCount()):
            visit(self.tree.topLevelItem(i), "", False)
        if not words and self._unfiltered_expanded is not None:
            expanded, self._unfiltered_expanded = self._unfiltered_expanded, None
            for it in self._tree_items():
                it.setExpanded(it.data(0, ROLE_SCOPE) in expanded)
            current = self.tree.currentItem()  # chosen while filtering: stays in view
            parent = current.parent() if current is not None else None
            while parent is not None:
                parent.setExpanded(True)
                parent = parent.parent()
            if current is not None:
                self.tree.scrollToItem(current)

    def _tree_items(self) -> list[QTreeWidgetItem]:
        out: list[QTreeWidgetItem] = []
        stack = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        while stack:
            it = stack.pop()
            out.append(it)
            stack.extend(it.child(j) for j in range(it.childCount()))
        return out

    # ------------------------------------------------------------------ photos
    def _show_scope(self, item) -> None:
        if item is None:
            self._set_scope_text("Jahr, Monat oder Ordner wählen")
            self._entries = []
            self.grid.clear()
            self.summary.setText("")
            self._update_buttons()
            return
        key = item.data(0, ROLE_SCOPE)
        folders = item.data(0, ROLE_FOLDERS) or []
        if key.startswith("f:"):
            self._set_scope_text(item.data(0, ROLE_FOLDER) or "(Hauptordner)")
        elif key.startswith("m:"):
            self._set_scope_text(f"{item.text(0)} {key[2:6]} · {len(folders)} Ordner")
        else:
            self._set_scope_text(f"{item.text(0)} · {len(folders)} Ordner")
        self._fill_tags(self._scope_entries())
        self._fill()

    def _scope_entries(self) -> list[Entry]:
        item = self.tree.currentItem()
        if item is None:
            return []
        key = item.data(0, ROLE_SCOPE)
        if key not in self._cache:
            self._cache[key] = self.archive.entries_in(item.data(0, ROLE_FOLDERS) or [])
        return self._cache[key]

    def _fill_tags(self, entries: list[Entry]) -> None:
        current = self.tag.currentData() or ""
        counts: dict[str, int] = {}
        for e in entries:
            if e.tag:
                counts[e.tag] = counts.get(e.tag, 0) + 1
        self.tag.blockSignals(True)
        self.tag.clear()
        self.tag.addItem("Alle Kategorien", "")
        for t, c in sorted(counts.items(), key=lambda kv: -kv[1]):
            self.tag.addItem(f"{t} ({c})", t)
        i = self.tag.findData(current)
        self.tag.setCurrentIndex(max(0, i))
        self.tag.setEnabled(bool(counts))
        self.tag.blockSignals(False)
        face_counts: dict[str, int] = {}
        for e in entries:
            for k in face_kinds(e.metrics) or ():
                face_counts[k] = face_counts.get(k, 0) + 1
        for i, (key, label) in enumerate(FACE_FILTERS):
            self.faces.setItemText(i, label if not key else f"{label} ({face_counts.get(key, 0)})")

    def _limit(self) -> int:
        n = self.count.limit()
        return len(self._scope_entries()) if n is None else n

    def min_grade(self) -> float | None:
        v = self.grade.value()
        return None if v <= GRADE_OFF else v / 10

    def _show_grade(self, v: int) -> None:
        self.grade_label.setText("alle" if v <= GRADE_OFF else f"{v / 10:.1f}".replace(".", ","))

    def _fill(self) -> None:
        self.grid.clear()
        self._items.clear()
        key = self.current_scope()
        if key is None:
            self._entries = []
            self._update_buttons()
            return
        self._split_search(key)
        relevance = self._relevance(key)
        if (self._clip_text or self._examples) and relevance is None:  # the search cannot run: say why instead of showing all
            self._choice = None
            self._entries = []
            self.summary.setText(self._search_problem)
            self._update_buttons()
            return
        self._relevance_now = relevance or {}
        ch = self.archive.choose(
            self._scope_entries(), self._limit(), min_grade=self.min_grade(),
            tag=self.tag.currentData() or "", faces=self.faces.currentData() or "",
            show_junk=self.show_junk.isChecked(),
            show_hidden=self.show_hidden.isChecked(), across=not key.startswith("f:"),
            relevance=relevance,
            min_relevance=search.cutoff(relevance or {}, self.strict.currentData(), exclude=set(self._examples)),
            only=self._place[1] if self._place else None,
            shape=self.shape.currentData() or "")
        self._choice = ch
        self._entries = ch.entries
        for e in ch.entries:
            item = QListWidgetItem()
            item.setData(ROLE_REL, e.rel)
            item.setSizeHint(self.grid.item_size())
            self._decorate(item, e)
            img = self._thumbs.get(e.rel)
            item.setIcon(QIcon(QPixmap.fromImage(img)) if img is not None else QIcon(self._placeholder))
            self.grid.addItem(item)
            self._items[e.rel] = item
            if img is None:
                self._request(e)
        self.summary.setText(self._summary(ch))
        self._update_filter_info()
        self._update_buttons()

    def _summary(self, ch: Choice) -> str:
        shown = len(ch.entries)
        if ch.total == 0:
            return "Keine analysierten Fotos."
        if self._place and not (self._clip_text or self._examples):
            where = f"aus {self._place[0]}"
            if shown == 0:
                text = f"Keine Fotos {where} passen zu den Filtern."
            elif shown < ch.matching:
                text = f"{ch.matching} Fotos {where}, zeigt die besten {shown}."
            else:
                text = f"Zeigt alle {shown} Fotos {where}."
            missing = ch.total - len(self._places(self.current_scope() or "")[0])
            if missing > 0:
                text += f" {missing} Fotos ohne GPS-Position können nicht dabei sein."
            if ch.unrated:
                text += f" {ch.unrated} noch ohne KI-Note sind ausgeblendet."
            return text
        if self._searching():
            q = self._search_label()
            if shown == 0:
                text = f"Nichts gefunden {q}."
                if self.strict.currentData() != search.LEVELS[0].key:
                    text += " Vielleicht mit Treffer „Weit“ – oder anders beschreiben, z. B. ein ganzer Satz."
            elif shown < ch.matching:
                text = f"{ch.matching} Treffer {q}, zeigt die {shown} passendsten."
            else:
                text = f"{shown} Treffer {q}, die passendsten zuerst."
            if ch.unsearched:
                text += f" {ch.unsearched} Fotos ohne KI-Daten wurden nicht durchsucht."
            if ch.unrated:
                text += f" {ch.unrated} noch ohne KI-Note sind ausgeblendet."
            return text
        if shown == 0:
            text = f"Keine Fotos passen zu den Filtern ({ch.total} insgesamt)."
        elif shown < ch.matching:
            text = f"Zeigt die besten {shown} von {ch.matching}"
        else:
            text = f"Zeigt alle {shown}"
        if shown and ch.matching < ch.total:
            text += f" passenden Fotos ({ch.total} insgesamt)."
        elif shown:
            text += " Fotos."
        if ch.unrated:
            text += f" {ch.unrated} noch ohne KI-Note sind ausgeblendet."
        return text

    def _decorate(self, item: QListWidgetItem, e: Entry) -> None:
        mark = self.archive.favourites().get(e.rel, 0)
        name = e.rel.rsplit("/", 1)[-1]
        prefix = ("✓ " if e.rel in self._used else "") + ("★ " if mark > 0 else ("⊘ " if mark < 0 else ""))
        second = []
        if (e.junk or 0.0) >= 0.5:
            second.append(f"⚠ {e.tag or 'Screenshot/Dokument'}?")
        else:
            if e.aesthetic is not None:
                second.append(f"{e.aesthetic:.1f}".replace(".", ","))
            if e.tag:
                second.append(e.tag)
        item.setText(f"{prefix}{name}" + ("\n" + " · ".join(second) if second else ""))
        item.setToolTip("\n".join(self._about(e)))

    def _about(self, e: Entry) -> list[str]:
        """What the tooltip and the large view say about a photo."""
        mark = self.archive.favourites().get(e.rel, 0)
        tip = [e.rel, f"Bewertung {e.score:.0f}/100 (im Ordner)" if e.score is not None else ""]
        if e.aesthetic is not None:
            tip.append(f"KI-Note {e.aesthetic:.1f}/10".replace(".", ",") + (f" · {e.tag}" if e.tag else ""))
        else:
            tip.append("noch ohne KI-Bewertung")
        if e.metrics is not None:
            n = len(e.metrics.faces or [])
            tip.append("keine Gesichter" if n == 0 else ("1 Gesicht" if n == 1 else f"{n} Gesichter"))
        tip.append(f"{e.width} × {e.height} px")
        where = self._places(self.current_scope() or "")[0].get(e.rel)
        if where:
            tip.append(f"Aufgenommen in {places.Place.from_key(where).label()}")
        if e.taken:
            tip.append(f"{e.taken:%d.%m.%Y %H:%M}")
        if e.hints:
            tip.append(e.hints)
        r = self._relevance_now.get(e.rel)
        if e.rel in self._examples:
            tip.append("Beispielfoto der Suche nach ähnlichen")
        elif r is not None and self._searching():
            fit = "sehr gut" if r >= search.VERY_GOOD else "gut" if r >= search.GOOD else "vielleicht"
            tip.append(f"Passt zur Suche: {fit}")
        if e.rel in self._used:
            where = self._used[e.rel]
            tip.append(f"✓ Schon verwendet: {where}" if where else "✓ Schon in der Collage")
        if mark > 0:
            tip.append("★ Favorit")
        elif mark < 0:
            tip.append("ausgeblendet")
        return [t for t in tip if t]

    def _request(self, e: Entry) -> None:
        if e.rel in self._pending:
            return
        src = self.archive.preview_path(e) or self.archive.path_of(e.rel)
        self._pending.add(e.rel)
        self._pool.start(_ThumbJob(self._loaded, e.rel, src))

    def _on_thumb(self, rel: str, img: QImage) -> None:
        self._pending.discard(rel)
        if img.isNull():
            return
        self._thumbs[rel] = img
        item = self._items.get(rel)
        if item is not None:
            item.setIcon(QIcon(QPixmap.fromImage(img)))

    # ------------------------------------------------------------------ search
    def _search_now(self) -> None:
        self._search_timer.stop()
        text = " ".join(self.search.text().split())
        if text != self._searched:
            self._searched = text
            self._fill()

    def _searching(self) -> bool:
        return bool(self._searched or self._examples)

    def _search_label(self) -> str:
        """„Trabant“ / ähnlich wie IMG_1.jpg / zu „Trabant“ und ähnlich wie 3 Fotos – for the summary."""
        parts = []
        if self._clip_text:
            parts.append(f"zu „{self._clip_text}“")
        if self._examples:
            n = len(self._examples)
            parts.append("ähnlich wie " + (self._examples[0].rsplit("/", 1)[-1] if n == 1 else f"{n} Fotos"))
        text = " und ".join(parts)
        if self._place:
            text += f" in {self._place[0]}"
        return text

    def _places(self, key: str) -> tuple[dict[str, str], dict]:
        """({rel: place key}, lookup table) of the scope ``key``."""
        if key not in self._place_cache:
            item = self.tree.currentItem()
            folders = item.data(0, ROLE_FOLDERS) or [] if item is not None and item.data(0, ROLE_SCOPE) == key else []
            found = self.archive.places(folders)
            self._place_cache[key] = (found, places.index(found))
        return self._place_cache[key]

    def _split_search(self, key: str) -> None:
        """Place name in the search text? Then that is a filter and the rest is
        searched in the photos. Quoted text is only searched in the photos."""
        text = self._searched
        self._place = None
        quotes = "\"'„“”‚‘’"
        if len(text) >= 2 and text[0] in quotes and text[-1] in quotes:
            self._clip_text = text[1:-1].strip()
            return
        self._clip_text = text
        if text:
            hit = places.split_query(text, self._places(key)[1])
            if hit is not None:
                name, self._clip_text, rels = hit
                self._place = (name, rels)

    def find_similar(self, rels: list[str]) -> None:
        """Search photos like ``rels`` (in every scope chosen from now on); [] ends it."""
        if rels:
            emb = self.archive.embeddings_of(rels)
            vec = search.example_vector([emb.get(r) for r in rels])
            if vec is None:
                self.summary.setText("Für die ausgewählten Fotos hat das NAS noch keine KI-Daten – ähnliche lassen "
                                     "sich erst nach der KI-Bewertung suchen.")
                return
            rels = [r for r in rels if r in emb]
        else:
            vec = None
        self._examples, self._example_vec = rels, vec
        n = len(rels)
        self.example_label.setText("" if not n else "Ähnlich wie " + (rels[0].rsplit("/", 1)[-1] if n == 1
                                                                       else f"{n} Fotos"))
        self.example_label.setToolTip("\n".join(rels))
        self.example_label.setVisible(bool(n))
        self.example_clear.setVisible(bool(n))
        self.search.setPlaceholderText("Optional zusätzlich beschreiben, z. B. Trabant Auto …" if n else
                                       "Im Bild suchen, z. B. Trabi, Kuchen, Sonnenuntergang am See …")
        self._fill()
        for rel, item in self._items.items():
            item.setSelected(rel in rels)

    def _relevance(self, key: str) -> dict[str, float] | None:
        """Relevance of the photos in the scope for the search text and/or the
        example photos, or None (no search, or it cannot run:
        :attr:`_search_problem` says why)."""
        self._search_problem = ""
        if not (self._clip_text or self._examples):
            self.search_dl.hide()
            return None
        if self._clip_text:  # the text needs the language model; examples alone do not
            missing = search.missing_packages()
            if missing:
                self._search_problem = (f"Für die Suche fehlen Python-Pakete ({', '.join(missing)}). Collagen einmal "
                                        "über collagen.sh neu starten – dann werden sie installiert.")
                return None
            if not search.model_ready():
                self.search_dl.show()
                self._search_problem = (f"Für die Suche wird einmalig ein Sprachmodell gebraucht "
                                        f"({search.DOWNLOAD_SIZE / 1e6:.0f} MB): Knopf „Suchmodell laden“.")
                return None
        self.search_dl.hide()
        emb = self._emb_cache.get(key)
        if emb is None:
            item = self.tree.currentItem()
            emb = self._emb_cache[key] = self.archive.embeddings(item.data(0, ROLE_FOLDERS) or [] if item else [])
        if not emb:
            if not self.archive.has_embeddings():
                self._search_problem = ("Die Suche braucht den neuen Stand des NAS-Programms: dort einmal „Neu "
                                        "bereitstellen“ (siehe nas/ANLEITUNG.md). Die KI-Daten erscheinen dann mit "
                                        "dem nächsten Zwischenstand, ohne neue Analyse.")
            else:
                self._search_problem = "Für diese Fotos hat das NAS noch keine KI-Daten – die KI-Bewertung läuft noch."
            return None
        ck = (key, self._clip_text, tuple(self._examples))
        if ck not in self._rel_cache:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            try:
                encoder = search.get_encoder() if self._clip_text else None  # about a second the first time
                self._rel_cache[ck] = search.relevance(encoder, self._clip_text, emb, self._example_vec)
            except Exception as ex:  # damaged model file, onnxruntime trouble, …
                self._search_problem = f"Die Suche funktioniert gerade nicht: {ex}"
                return None
            finally:
                QApplication.restoreOverrideCursor()
        return self._rel_cache[ck]

    def _download_model(self) -> None:
        if self._download is not None:
            return
        dlg = QProgressDialog("Suchmodell wird geladen …", "Abbrechen", 0, 1000, self)
        dlg.setWindowTitle("Suchmodell")
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setValue(0)
        sig = self._download = _Download(self)
        cancel = threading.Event()
        dlg.canceled.connect(cancel.set)

        def progress(done: int, total: int) -> None:
            dlg.setValue(int(1000 * done / max(total, 1)))
            dlg.setLabelText(f"Suchmodell wird geladen … {done / 1e6:.0f} von {total / 1e6:.0f} MB")

        def finished(error: str) -> None:
            self._download = None
            dlg.reset()
            dlg.close()
            if error == "abgebrochen":
                return
            if error:
                QMessageBox.warning(self, "Suchmodell", f"Das Suchmodell ließ sich nicht laden:\n{error}")
                return
            self._fill()

        sig.progress.connect(progress)
        sig.finished.connect(finished)

        def work() -> None:
            try:
                search.download(progress=sig.progress.emit, cancelled=cancel.is_set)
                msg = ""
            except search.DownloadCancelled:
                msg = "abgebrochen"
            except Exception as ex:  # network, disk full, checksum
                msg = str(ex) or type(ex).__name__
            try:
                sig.finished.emit(msg)
            except RuntimeError:  # window closed meanwhile
                pass

        threading.Thread(target=work, daemon=True, name="suchmodell").start()

    # ------------------------------------------------------------------ actions
    def _update_buttons(self) -> None:
        sel = bool(self.grid.selectedItems())
        self.big_btn.setEnabled(sel or self.grid.currentItem() is not None)
        self.similar_btn.setEnabled(sel)
        self.fav_btn.setEnabled(sel)
        self.hide_btn.setEnabled(sel)
        self.add_btn.setEnabled(sel)
        self.add_all_btn.setEnabled(bool(self._entries))
        self.open_btn.setEnabled(self.current_folder() is not None)
        self.open_btn.setToolTip("" if self.current_folder() is not None else "Nur für einen einzelnen Ordner")
        rels = self.grid.selected_rels()
        fav = self.archive.favourites()
        all_fav = bool(rels) and all(fav.get(r, 0) > 0 for r in rels)
        all_hidden = bool(rels) and all(fav.get(r, 0) < 0 for r in rels)
        self.fav_btn.setText("☆" if all_fav else "★")
        self.fav_btn.setToolTip("Kein Favorit mehr (Taste F)" if all_fav else "Favoriten stehen immer vorne (Taste F)")
        self.hide_btn.setText("Wieder zeigen" if all_hidden else "Ausblenden")

    def _mark(self, value: int) -> None:
        """Toggle favourite (1) or hidden (-1) for the selected photos."""
        rels = self.grid.selected_rels()
        if not rels:
            return
        fav = self.archive.favourites()
        same = all(fav.get(r, 0) == value for r in rels)
        for r in rels:
            self.archive.set_favourite(r, 0 if same else value)
        keep = set(rels)
        self._fill()
        for rel, item in self._items.items():
            item.setSelected(rel in keep)

    # ------------------------------------------------------------------ large view
    def show_preview(self, rel: str | None = None) -> None:
        """Leertaste: the photo large (the NAS preview, 1600 px); arrow keys browse."""
        from .viewer import Action, PhotoViewer

        keys = [e.rel for e in self._entries]
        if rel is None:
            item = self.grid.currentItem()
            if item is None or not item.isSelected():
                sel = self.grid.selectedItems()
                item = sel[0] if sel else item
            rel = item.data(ROLE_REL) if item is not None else None
        if rel not in keys:
            return
        entries = {e.rel: e for e in self._entries}

        def load(r):
            i = keys.index(r)
            for k in keys[i:i + 2]:  # this one and the next (browsing goes on)
                self._request_big(entries[k])
            return self._big.get(r) or self._thumbs.get(r)

        def describe(r):
            e = entries[r]
            lines = self._about(e)
            name = r.rsplit("/", 1)[-1]
            return name, f"<b>{html.escape(name)}</b> · " + " · ".join(html.escape(t) for t in lines[1:])

        def actions(r):
            fav = self.archive.favourites().get(r, 0) > 0
            return [Action("In den Fotopool", "Return", lambda: self._add([r])),
                    Action("Kein Favorit mehr" if fav else "★ Favorit", "F", lambda: self._favourite(r, not fav))]

        if self._viewer is not None:
            self._viewer.close()
        viewer = PhotoViewer(self, keys, keys.index(rel), load, describe, actions)
        viewer.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        viewer.destroyed.connect(lambda: setattr(self, "_viewer", None))
        self._viewer = viewer
        viewer.show()

    def _favourite(self, rel: str, on: bool) -> None:
        self.archive.set_favourite(rel, 1 if on else 0)
        item = self._items.get(rel)
        e = next((x for x in self._entries if x.rel == rel), None)
        if item is not None and e is not None:
            self._decorate(item, e)

    def _request_big(self, e: Entry) -> None:
        if e.rel in self._big or e.rel in self._big_pending:
            return
        src = self.archive.preview_path(e) or self.archive.path_of(e.rel)
        self._big_pending.add(e.rel)
        self._pool.start(_ThumbJob(self._big_loaded, e.rel, src, edge=1600))

    def _on_big(self, rel: str, img: QImage) -> None:
        self._big_pending.discard(rel)
        if img.isNull():
            return
        self._big[rel] = img
        while len(self._big) > 8:  # 1600-px pictures: keep only the last few
            self._big.pop(next(iter(self._big)))
        if self._viewer is not None:
            self._viewer.image_ready(rel)

    def _add(self, rels: list[str]) -> None:
        if rels:
            self.addRequested.emit([self.archive.path_of(r) for r in rels])

    def _open_folder(self) -> None:
        folder = self.current_folder()
        if folder is not None:
            self.openFolderRequested.emit(self.archive.root / folder)

    # ------------------------------------------------------------------ side bar
    def _set_scope_text(self, text: str) -> None:
        self._scope_text = text
        self._update_scope_btn()

    def _update_scope_btn(self) -> None:
        arrow = "▾" if self.tree_box.isVisibleTo(self) else "▸"
        width = max(40, self.scope_btn.width() - 16)
        text = self.scope_btn.fontMetrics().elidedText(f"{arrow} {self._scope_text}", Qt.TextElideMode.ElideMiddle, width)
        self.scope_btn.setText(text.replace("&", "&&"))
        self.scope_btn.setToolTip(self._scope_text + "\n\nKlick: Baum mit Jahren, Monaten und Ordnern zeigen oder "
                                  "einklappen. Doppelklick oder Enter auf einen Eintrag wählt ihn und klappt ein.")

    def _show_tree(self, show: bool) -> None:
        self.tree_box.setVisible(show)
        if self.scope_btn.isChecked() != show:
            self.scope_btn.blockSignals(True)
            self.scope_btn.setChecked(show)
            self.scope_btn.blockSignals(False)
        self._update_scope_btn()
        if show:
            self.tree.setFocus()
        else:
            self.grid.setFocus()

    def fold_tree(self) -> None:
        """A year, month or folder is chosen: make room for the photos."""
        self._show_tree(False)

    def _show_filters(self, show: bool) -> None:
        self.filter_box.setVisible(show)
        self.filter_btn.setArrowType(Qt.ArrowType.DownArrow if show else Qt.ArrowType.RightArrow)

    def _update_filter_info(self) -> None:
        """The filters in effect, in one line next to the folded filter button."""
        parts = []
        if self.min_grade() is not None:
            parts.append(f"KI ab {self.grade_label.text()}")
        for c in (self.tag, self.faces, self.shape):
            if c.currentIndex() > 0:
                parts.append(c.currentText().split(" (")[0])
        if self.show_junk.isChecked():
            parts.append("mit Screenshots")
        if self.show_hidden.isChecked():
            parts.append("mit Ausgeblendeten")
        n = self.count.limit()
        text = ("alle" if n is None else f"beste {n}") + "".join(f" · {p}" for p in parts)
        self.filter_info.setText(text)
        self.filter_info.setToolTip(text)

    def _key_action(self, action: str) -> None:
        if action == "preview":
            self.show_preview()
        elif action == "favourite":
            self._mark(1)
        elif action == "hide":
            self._mark(-1)
        elif action == "similar":
            self.find_similar(self.grid.selected_rels())
        elif action == "shape":
            self.shape.setCurrentIndex((self.shape.currentIndex() + 1) % self.shape.count())
        elif action == "add":
            self._add(self.grid.selected_rels())

    def set_thumb_size(self, size: int) -> None:
        self.grid.set_thumb_size(size)
        if self.thumb_size.value() != self.grid.thumb:
            self.thumb_size.blockSignals(True)
            self.thumb_size.setValue(self.grid.thumb)
            self.thumb_size.blockSignals(False)
        self.thumbSizeChanged.emit(self.grid.thumb)

    def _grid_thumb_changed(self, size: int) -> None:
        self.set_thumb_size(size)

    def set_used(self, used: dict[Path, str]) -> None:
        """Mark photos that are in a collage already: {path: "Jan, Mär"} ("" = this collage)."""
        root = self.archive.root
        marks = {}
        for path, where in used.items():
            try:
                marks[Path(path).relative_to(root).as_posix()] = where
            except ValueError:  # not from the archive
                pass
        if marks == self._used:
            return
        changed = set(marks) | set(self._used)
        self._used = marks
        entries = {e.rel: e for e in self._entries}
        for rel in changed:
            item = self._items.get(rel)
            if item is not None and rel in entries:
                self._decorate(item, entries[rel])

    def eventFilter(self, obj, event) -> bool:
        if (obj is self.tree and event.type() == QEvent.Type.KeyPress
                and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Escape)):
            self.fold_tree()
            return True
        return super().eventFilter(obj, event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._update_scope_btn()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.archive.generation != self._generation and not self.archive.copying():
            self.reload()  # a newer state arrived while the pool tab was shown
        self._update_scope_btn()

    def shutdown(self) -> None:
        """Stop loading previews (the main window closes)."""
        if self._viewer is not None:
            self._viewer.close()
        self._pool.clear()
        self._pool.waitForDone(2000)

    def closeEvent(self, event) -> None:
        self.shutdown()
        super().closeEvent(event)
