"""Window "Beste Fotos": browse the photo archive analysed on the NAS, folder by
folder, best and most varied photos first, and take them into the collage."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QMimeData, QObject, QRunnable, QSize, Qt, QThreadPool, QUrl, Signal
from PySide6.QtGui import QIcon, QImage, QImageReader, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.archive import Archive, Entry

THUMB = 220
ROLE_REL = Qt.ItemDataRole.UserRole
ROLE_FOLDER = Qt.ItemDataRole.UserRole + 1


class _Loaded(QObject):
    done = Signal(str, QImage)


class _ThumbJob(QRunnable):
    def __init__(self, signals: _Loaded, rel: str, path: Path):
        super().__init__()
        self.signals, self.rel, self.path = signals, rel, path

    def run(self) -> None:
        reader = QImageReader(str(self.path))
        reader.setAutoTransform(True)
        size = reader.size()
        if size.isValid() and max(size.width(), size.height()) > THUMB:
            size.scale(THUMB, THUMB, Qt.AspectRatioMode.KeepAspectRatio)
            reader.setScaledSize(size)
        img = reader.read()
        try:
            self.signals.done.emit(self.rel, img)
        except RuntimeError:  # window closed meanwhile
            pass


class PhotoGrid(QListWidget):
    """Previews; dragging gives the original files (to the pool or the collage)."""

    def __init__(self, archive: Archive, parent=None):
        super().__init__(parent)
        self.archive = archive
        self.setViewMode(QListWidget.ViewMode.IconMode)
        self.setIconSize(QSize(THUMB, THUMB))
        self.setGridSize(QSize(THUMB + 16, THUMB + 40))
        self.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.setMovement(QListWidget.Movement.Static)
        self.setUniformItemSizes(True)
        self.setWordWrap(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)

    def mimeData(self, items):
        md = QMimeData()
        md.setUrls([QUrl.fromLocalFile(str(self.archive.path_of(it.data(ROLE_REL)))) for it in items])
        return md

    def selected_rels(self) -> list[str]:
        return [it.data(ROLE_REL) for it in self.selectedItems()]


class ArchiveBrowser(QDialog):
    """Non-modal window; ``addRequested(paths)`` puts photos into the pool,
    ``openFolderRequested(path)`` opens a whole folder."""

    addRequested = Signal(list)
    openFolderRequested = Signal(object)

    def __init__(self, archive: Archive, parent=None, count: int = 12):
        super().__init__(parent)
        self.archive = archive
        self.setWindowTitle(f"Beste Fotos – {archive.root}")
        self.resize(1180, 760)
        self._thumbs: dict[str, QImage] = {}
        self._items: dict[str, QListWidgetItem] = {}
        self._pending: set[str] = set()
        self._entries: list[Entry] = []
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(4)  # reading over the network: a few at a time
        self._loaded = _Loaded(self)
        self._loaded.done.connect(self._on_thumb)
        self._placeholder = QPixmap(THUMB, THUMB * 2 // 3)
        self._placeholder.fill(Qt.GlobalColor.lightGray)

        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.state = QLabel()
        self.state.setWordWrap(True)
        top.addWidget(self.state, 1)
        self.refresh_btn = QPushButton("Aktualisieren")
        self.refresh_btn.setToolTip("Neuen Stand der Analyse vom NAS holen")
        self.refresh_btn.clicked.connect(lambda: self.reload(force=True))
        top.addWidget(self.refresh_btn)
        lay.addLayout(top)

        split = QSplitter()
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Ordner suchen, z. B. Ostsee oder 26-07")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._apply_filter)
        ll.addWidget(self.filter)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Ordner", "Fotos"])
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.currentItemChanged.connect(lambda cur, _prev: self._show_folder(cur))
        ll.addWidget(self.tree)
        split.addWidget(left)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        head = QHBoxLayout()
        self.title = QLabel()
        self.title.setStyleSheet("font-weight: bold")
        head.addWidget(self.title, 1)
        head.addWidget(QLabel("Anzahl"))
        self.count = QSpinBox()
        self.count.setRange(3, 200)
        self.count.setValue(count)
        self.count.setToolTip("Wie viele der besten Fotos angezeigt werden")
        self.count.valueChanged.connect(lambda _v: self._fill())
        head.addWidget(self.count)
        self.show_hidden = QCheckBox("Ausgeblendete zeigen")
        self.show_hidden.toggled.connect(lambda _v: self._fill())
        head.addWidget(self.show_hidden)
        rl.addLayout(head)
        self.grid = PhotoGrid(archive)
        self.grid.itemDoubleClicked.connect(lambda it: self.addRequested.emit([archive.path_of(it.data(ROLE_REL))]))
        self.grid.itemSelectionChanged.connect(self._update_buttons)
        rl.addWidget(self.grid, 1)
        hint = QLabel("Reihenfolge: beste und abwechslungsreichste zuerst, eigene Favoriten ganz vorne. "
                      "Fotos auf den Fotopool oder die Collage ziehen – oder doppelklicken.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: palette(placeholder-text)")
        rl.addWidget(hint)
        btns = QHBoxLayout()
        self.fav_btn = QPushButton("★ Favorit")
        self.fav_btn.setToolTip("Favoriten stehen immer vorne (Taste F)")
        self.fav_btn.clicked.connect(lambda: self._mark(1))
        self.hide_btn = QPushButton("Ausblenden")
        self.hide_btn.setToolTip("Dieses Foto nicht mehr vorschlagen (Taste H)")
        self.hide_btn.clicked.connect(lambda: self._mark(-1))
        self.add_btn = QPushButton("Ausgewählte in den Fotopool")
        self.add_btn.clicked.connect(lambda: self._add(self.grid.selected_rels()))
        self.add_all_btn = QPushButton("Alle angezeigten in den Fotopool")
        self.add_all_btn.clicked.connect(lambda: self._add([e.rel for e in self._entries]))
        self.open_btn = QPushButton("Ganzen Ordner öffnen")
        self.open_btn.clicked.connect(self._open_folder)
        for b in (self.fav_btn, self.hide_btn):
            btns.addWidget(b)
        btns.addStretch(1)
        for b in (self.open_btn, self.add_all_btn, self.add_btn):
            btns.addWidget(b)
        rl.addLayout(btns)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        split.setSizes([330, 850])
        lay.addWidget(split, 1)
        QShortcut(QKeySequence("F"), self, lambda: self._mark(1))
        QShortcut(QKeySequence("H"), self, lambda: self._mark(-1))
        self.reload()

    # ------------------------------------------------------------------ data
    def reload(self, force: bool = False) -> None:
        if force:
            self.archive.refresh(force=True)
        current = self.current_folder()
        folders = self.archive.folders()
        self.tree.blockSignals(True)
        self.tree.clear()
        groups: dict[str, QTreeWidgetItem] = {}
        select = None
        for f in folders:
            top, _, rest = f.folder.partition("/")
            if rest:
                parent = groups.get(top)
                if parent is None:
                    parent = QTreeWidgetItem(self.tree, [top, ""])
                    parent.setFlags(parent.flags() & ~Qt.ItemFlag.ItemIsSelectable)
                    groups[top] = parent
                    parent.setData(1, Qt.ItemDataRole.UserRole, 0)
                    parent.setTextAlignment(1, Qt.AlignmentFlag.AlignRight)
                item = QTreeWidgetItem(parent, [rest, str(f.photos)])
                parent.setData(1, Qt.ItemDataRole.UserRole, parent.data(1, Qt.ItemDataRole.UserRole) + f.photos)
                parent.setText(1, str(parent.data(1, Qt.ItemDataRole.UserRole)))
            else:
                item = QTreeWidgetItem(self.tree, [f.folder or "(Hauptordner)", str(f.photos)])
            item.setData(0, ROLE_FOLDER, f.folder)
            if f.first and f.last:
                span = f"{f.first:%d.%m.%Y}" if f.first.date() == f.last.date() else \
                    f"{f.first:%d.%m.} – {f.last:%d.%m.%Y}"
                item.setToolTip(0, f"{f.folder}\n{f.photos} Fotos, {span}")
            item.setTextAlignment(1, Qt.AlignmentFlag.AlignRight)
            if f.folder == current:
                select = item
        # newest year open, newest folders on top
        self.tree.sortItems(0, Qt.SortOrder.DescendingOrder)
        if groups:
            newest = max(groups)
            groups[newest].setExpanded(True)
        self.tree.blockSignals(False)
        total = sum(f.photos for f in folders)
        pub = self.archive.published()
        st = self.archive.status()
        text = f"{total} Fotos in {len(folders)} Ordnern analysiert"
        rated = self.archive.ai_count()
        if rated:
            text += f", {'alle' if rated >= total else rated} mit KI bewertet"
        if pub:
            text += f" · Stand {pub:%d.%m.%Y %H:%M}"
        if st.get("zustand") == "läuft":
            text += f" · Das NAS analysiert gerade: {st.get('meldung', '')}"
        if not folders:
            text = ("Noch keine Ergebnisse. Die Analyse auf dem NAS läuft vielleicht noch – "
                    "Zwischenstände erscheinen etwa alle 15 Minuten.")
        self.state.setText(text)
        self._apply_filter(self.filter.text())
        if select is not None:
            self.tree.setCurrentItem(select)
        elif folders and self.tree.currentItem() is None:
            first = self.tree.topLevelItem(0)
            if first is not None and first.childCount():
                first = first.child(0)
            self.tree.setCurrentItem(first)
        else:
            self._show_folder(self.tree.currentItem())

    def current_folder(self) -> str | None:
        item = self.tree.currentItem() if hasattr(self, "tree") else None
        return item.data(0, ROLE_FOLDER) if item is not None else None

    def _apply_filter(self, text: str) -> None:
        words = text.lower().split()
        for i in range(self.tree.topLevelItemCount()):
            top = self.tree.topLevelItem(i)
            if top.childCount():
                visible = 0
                for j in range(top.childCount()):
                    ch = top.child(j)
                    hit = all(w in (ch.data(0, ROLE_FOLDER) or "").lower() for w in words)
                    ch.setHidden(not hit)
                    visible += hit
                top.setHidden(visible == 0)
                if words and visible:
                    top.setExpanded(True)
            else:
                top.setHidden(not all(w in (top.data(0, ROLE_FOLDER) or "").lower() for w in words))

    def _show_folder(self, item) -> None:
        folder = item.data(0, ROLE_FOLDER) if item is not None else None
        if folder is None:
            self.title.setText("Ordner links auswählen")
            self._entries = []
            self.grid.clear()
            self._update_buttons()
            return
        self.title.setText(folder or "(Hauptordner)")
        self._fill()

    def _fill(self) -> None:
        folder = self.current_folder()
        self.grid.clear()
        self._items.clear()
        if folder is None:
            self._entries = []
            self._update_buttons()
            return
        n = self.count.value()
        if self.show_hidden.isChecked():
            entries = self.archive.folder_entries(folder)
            fav = self.archive.favourites()
            entries.sort(key=lambda e: 0 if fav.get(e.rel, 0) > 0 else 1)
            entries = entries[:n]
        else:
            entries = self.archive.best(folder, n)
        self._entries = entries
        for e in entries:
            item = QListWidgetItem()
            item.setData(ROLE_REL, e.rel)
            self._decorate(item, e)
            img = self._thumbs.get(e.rel)
            item.setIcon(QIcon(QPixmap.fromImage(img)) if img is not None else QIcon(self._placeholder))
            self.grid.addItem(item)
            self._items[e.rel] = item
            if img is None:
                self._request(e)
        self._update_buttons()

    def _decorate(self, item: QListWidgetItem, e: Entry) -> None:
        mark = self.archive.favourites().get(e.rel, 0)
        name = e.rel.rsplit("/", 1)[-1]
        prefix = "★ " if mark > 0 else ("⊘ " if mark < 0 else "")
        item.setText(f"{prefix}{name}")
        tip = [name, f"Bewertung {e.score:.0f}/100" if e.score is not None else ""]
        if e.aesthetic is not None:
            tip.append(f"KI-Ästhetik {e.aesthetic:.1f}/10" + (f" · {e.tag}" if e.tag else ""))
        tip.append(f"{e.width} × {e.height} px")
        if e.taken:
            tip.append(f"{e.taken:%d.%m.%Y %H:%M}")
        if e.hints:
            tip.append(e.hints)
        if mark > 0:
            tip.append("★ Favorit")
        elif mark < 0:
            tip.append("ausgeblendet")
        item.setToolTip("\n".join(t for t in tip if t))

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

    # ------------------------------------------------------------------ actions
    def _update_buttons(self) -> None:
        sel = bool(self.grid.selectedItems())
        self.fav_btn.setEnabled(sel)
        self.hide_btn.setEnabled(sel)
        self.add_btn.setEnabled(sel)
        self.add_all_btn.setEnabled(bool(self._entries))
        self.open_btn.setEnabled(self.current_folder() is not None)
        rels = self.grid.selected_rels()
        fav = self.archive.favourites()
        all_fav = bool(rels) and all(fav.get(r, 0) > 0 for r in rels)
        all_hidden = bool(rels) and all(fav.get(r, 0) < 0 for r in rels)
        self.fav_btn.setText("★ Kein Favorit mehr" if all_fav else "★ Favorit")
        self.hide_btn.setText("Wieder vorschlagen" if all_hidden else "Ausblenden")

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

    def _add(self, rels: list[str]) -> None:
        if rels:
            self.addRequested.emit([self.archive.path_of(r) for r in rels])

    def _open_folder(self) -> None:
        folder = self.current_folder()
        if folder is not None:
            self.openFolderRequested.emit(self.archive.root / folder)

    def closeEvent(self, event) -> None:
        self._pool.clear()
        self._pool.waitForDone(2000)
        super().closeEvent(event)
