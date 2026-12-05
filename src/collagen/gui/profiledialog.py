"""Dialog to manage format profiles (size in mm or px, bleed, safety margin, zones)."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.profiles import Profile, ProfileStore, Zone, load_profile, save_profile
from ..core.units import mm_to_px, px_to_mm
from .theme import warn_color

QUICK_RATIOS = [
    ("1:1", 1, 1),
    ("4:5", 4, 5),
    ("3:2", 3, 2),
    ("2:1", 2, 1),
    ("16:9", 16, 9),
    ("A-Format (1:√2)", 1, 2**0.5),
]


def _spin(maximum: float = 2000.0, decimals: int = 2, suffix: str = " mm") -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setRange(0.0, maximum)
    s.setDecimals(decimals)
    s.setSuffix(suffix)
    s.setKeyboardTracking(False)
    return s


class ProfileDialog(QDialog):
    def __init__(self, store: ProfileStore, current: str | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Formate und Profile")
        self.resize(820, 560)
        self.store = store
        self.profiles: list[Profile] = []
        self.current: Profile | None = None
        self.dirty = False
        self._updating = False

        self.list = QListWidget()
        self.list.currentRowChanged.connect(self._select)
        btn_new = QPushButton("Neu")
        btn_dup = QPushButton("Duplizieren")
        btn_del = QPushButton("Löschen")
        btn_imp = QPushButton("Importieren …")
        btn_exp = QPushButton("Exportieren …")
        btn_new.clicked.connect(self._new)
        btn_dup.clicked.connect(self._duplicate)
        btn_del.clicked.connect(self._delete)
        btn_imp.clicked.connect(self._import)
        btn_exp.clicked.connect(self._export)
        left = QVBoxLayout()
        left.addWidget(self.list)
        for b in (btn_new, btn_dup, btn_del, btn_imp, btn_exp):
            left.addWidget(b)

        self.name = QLineEdit()
        self.w_mm, self.h_mm = _spin(), _spin()
        self.w_mm.setMinimum(1)
        self.h_mm.setMinimum(1)
        self.dpi = QSpinBox()
        self.dpi.setRange(72, 1200)
        self.dpi.setSuffix(" dpi")
        self.w_px, self.h_px = QSpinBox(), QSpinBox()
        for s in (self.w_px, self.h_px):
            s.setRange(1, 100000)
            s.setSuffix(" px")
            s.setKeyboardTracking(False)
        self.lock = QCheckBox("Seitenverhältnis sperren")
        self.ratio = QComboBox()
        self.ratio.addItem("Schnellwahl Seitenverhältnis …")
        for label, _, _ in QUICK_RATIOS:
            self.ratio.addItem(label)
        self.ratio.activated.connect(self._apply_ratio)
        self.bleed, self.safety = _spin(50), _spin(50)
        self.max_mb = _spin(500, 1, " MB")
        self.max_mb.setSpecialValueText("keine Begrenzung")
        self.info = QLabel()

        size_row = QHBoxLayout()
        size_row.addWidget(self.w_mm)
        size_row.addWidget(QLabel("×"))
        size_row.addWidget(self.h_mm)
        px_row = QHBoxLayout()
        px_row.addWidget(self.w_px)
        px_row.addWidget(QLabel("×"))
        px_row.addWidget(self.h_px)

        form = QFormLayout()
        form.addRow("Name", self.name)
        form.addRow("Endformat", size_row)
        form.addRow("Auflösung", self.dpi)
        form.addRow("in Pixeln", px_row)
        form.addRow("", self.lock)
        form.addRow("", self.ratio)
        form.addRow("Beschnittzugabe (je Seite)", self.bleed)
        form.addRow("Sicherheitsabstand", self.safety)
        form.addRow("Max. Dateigröße", self.max_mb)
        form.addRow("", self.info)

        self.zones = QTableWidget(0, 6)
        self.zones.setHorizontalHeaderLabels(["Name", "Form", "x (mm)", "y (mm)", "Breite", "Höhe"])
        self.zones.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.zones.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.zones.itemChanged.connect(self._zones_changed)
        z_add = QPushButton("Sperrzone hinzufügen")
        z_del = QPushButton("Entfernen")
        z_add.clicked.connect(self._add_zone)
        z_del.clicked.connect(self._del_zone)
        zbox = QGroupBox("Sperrzonen (z. B. Spiralbindung, Aufhängeloch) – Ursprung oben links im Endformat")
        zl = QVBoxLayout(zbox)
        zl.addWidget(self.zones)
        zb = QHBoxLayout()
        zb.addWidget(z_add)
        zb.addWidget(z_del)
        zb.addStretch()
        zl.addLayout(zb)

        self.readonly_note = QLabel("Vorbelegtes Profil – zum Ändern bitte duplizieren.")
        self.readonly_note.setStyleSheet(f"color: {warn_color()};")
        right = QVBoxLayout()
        right.addWidget(self.readonly_note)
        right.addLayout(form)
        right.addWidget(zbox)
        self.editor = QWidget()
        self.editor.setLayout(right)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Übernehmen")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)

        main = QHBoxLayout()
        main.addLayout(left, 1)
        main.addWidget(self.editor, 3)
        outer = QVBoxLayout(self)
        outer.addLayout(main)
        outer.addWidget(buttons)

        for s in (self.w_mm, self.h_mm, self.bleed, self.safety, self.max_mb):
            s.valueChanged.connect(self._field_changed)
        self.dpi.valueChanged.connect(self._field_changed)
        self.w_px.valueChanged.connect(lambda v: self._px_changed("w"))
        self.h_px.valueChanged.connect(lambda v: self._px_changed("h"))
        self.name.textEdited.connect(self._field_changed)
        self._last_w, self._last_h = 1.0, 1.0

        self._reload(current)

    # ---------------------------------------------------------- list
    def _reload(self, select: str | None = None) -> None:
        self.profiles = self.store.list()
        self.list.blockSignals(True)
        self.list.clear()
        for p in self.profiles:
            self.list.addItem(p.name + ("  (vorbelegt)" if p.builtin else ""))
        self.list.blockSignals(False)
        idx = next((i for i, p in enumerate(self.profiles) if p.name == select), 0)
        self.list.setCurrentRow(idx)
        self._select(idx)

    def _select(self, row: int) -> None:
        if not self._commit_current():
            return
        if row < 0 or row >= len(self.profiles):
            return
        self.current = self.profiles[row]
        self._load_fields(self.current)

    def selected_name(self) -> str | None:
        return self.current.name if self.current else None

    # ---------------------------------------------------------- fields
    def _load_fields(self, p: Profile) -> None:
        self._updating = True
        self.name.setText(p.name)
        self.w_mm.setValue(p.width_mm)
        self.h_mm.setValue(p.height_mm)
        self.dpi.setValue(p.dpi)
        self.bleed.setValue(p.bleed_mm)
        self.safety.setValue(p.safety_mm)
        self.max_mb.setValue(p.max_file_mb or 0)
        self.zones.setRowCount(0)
        for z in p.zones:
            self._append_zone_row(z)
        self._last_w, self._last_h = p.width_mm, p.height_mm
        self._updating = False
        self._sync_px()
        self.editor.setEnabled(True)
        for w in (self.name, self.w_mm, self.h_mm, self.dpi, self.w_px, self.h_px, self.bleed, self.safety,
                  self.max_mb, self.zones, self.lock, self.ratio):
            w.setEnabled(not p.builtin)
        self.readonly_note.setVisible(p.builtin)

    def _append_zone_row(self, z: Zone) -> None:
        r = self.zones.rowCount()
        self.zones.insertRow(r)
        self.zones.setItem(r, 0, QTableWidgetItem(z.name))
        combo = QComboBox()
        combo.addItems(["Rechteck", "Ellipse"])
        combo.setCurrentIndex(1 if z.kind == "ellipse" else 0)
        combo.currentIndexChanged.connect(self._zones_changed)
        self.zones.setCellWidget(r, 1, combo)
        for c, v in enumerate((z.x, z.y, z.w, z.h), start=2):
            self.zones.setItem(r, c, QTableWidgetItem(f"{v:.2f}"))

    def _sync_px(self) -> None:
        self._updating = True
        dpi = self.dpi.value()
        self.w_px.setValue(mm_to_px(self.w_mm.value(), dpi))
        self.h_px.setValue(mm_to_px(self.h_mm.value(), dpi))
        total_w = mm_to_px(self.w_mm.value() + 2 * self.bleed.value(), dpi)
        total_h = mm_to_px(self.h_mm.value() + 2 * self.bleed.value(), dpi)
        self.info.setText(f"Exportgröße inkl. Beschnitt: <b>{total_w} × {total_h} px</b>")
        self._updating = False

    def _field_changed(self, *_):
        if self._updating:
            return
        if self.lock.isChecked():
            self._updating = True
            w, h = self.w_mm.value(), self.h_mm.value()
            if abs(w - self._last_w) > 1e-9 and self._last_w > 0:
                self.h_mm.setValue(h * w / self._last_w if abs(h - self._last_h) < 1e-9 else h)
            elif abs(h - self._last_h) > 1e-9 and self._last_h > 0:
                self.w_mm.setValue(w * h / self._last_h)
            self._updating = False
        self._last_w, self._last_h = self.w_mm.value(), self.h_mm.value()
        self.dirty = True
        self._sync_px()

    def _px_changed(self, which: str) -> None:
        if self._updating:
            return
        dpi = self.dpi.value()
        self._updating = True
        if which == "w":
            self.w_mm.setValue(px_to_mm(self.w_px.value(), dpi))
        else:
            self.h_mm.setValue(px_to_mm(self.h_px.value(), dpi))
        self._updating = False
        self._field_changed()

    def _apply_ratio(self, index: int) -> None:
        if index <= 0:
            return
        _, a, b = QUICK_RATIOS[index - 1]
        w = self.w_mm.value()
        portrait = self.h_mm.value() > w
        ratio = a / b
        self._updating = True
        if portrait and ratio >= 1:
            self.h_mm.setValue(w * ratio)
        else:
            self.h_mm.setValue(w / ratio)
        self._updating = False
        self.ratio.setCurrentIndex(0)
        self._field_changed()

    def _zones_changed(self, *_):
        if not self._updating:
            self.dirty = True

    def _add_zone(self) -> None:
        self._append_zone_row(Zone("Sperrzone", "rect", 0, 0, self.w_mm.value(), 10))
        self.dirty = True

    def _del_zone(self) -> None:
        rows = sorted({i.row() for i in self.zones.selectedIndexes()}, reverse=True)
        for r in rows:
            self.zones.removeRow(r)
        self.dirty = True

    def _read_fields(self) -> Profile:
        zones = []
        for r in range(self.zones.rowCount()):
            def num(c):
                item = self.zones.item(r, c)
                return float((item.text() if item else "0").replace(",", "."))

            name_item = self.zones.item(r, 0)
            kind = "ellipse" if self.zones.cellWidget(r, 1).currentIndex() == 1 else "rect"
            zones.append(Zone(name_item.text() if name_item else "Sperrzone", kind, num(2), num(3), num(4), num(5)))
        return Profile(
            name=self.name.text().strip() or "Neues Profil",
            width_mm=self.w_mm.value(),
            height_mm=self.h_mm.value(),
            dpi=self.dpi.value(),
            bleed_mm=self.bleed.value(),
            safety_mm=self.safety.value(),
            zones=zones,
            max_file_mb=self.max_mb.value() or None,
        )

    def _commit_current(self) -> bool:
        """Save edits of the current user profile. Returns False on invalid input."""
        if not self.dirty or self.current is None or self.current.builtin:
            self.dirty = False
            return True
        try:
            new = self._read_fields()
        except ValueError:
            QMessageBox.warning(self, "Ungültige Eingabe", "Bitte bei den Sperrzonen nur Zahlen eintragen.")
            return False
        if new.name != self.current.name:
            if any(p.name == new.name for p in self.profiles if p is not self.current):
                QMessageBox.warning(self, "Name vergeben", f"Ein Profil „{new.name}“ gibt es schon.")
                return False
            self.store.delete(self.current.name)
        self.store.save(new)
        self.dirty = False
        self.current = new
        return True

    # ---------------------------------------------------------- actions
    def _unique(self, base: str) -> str:
        names = {p.name for p in self.store.list()}
        name, i = base, 2
        while name in names:
            name = f"{base} {i}"
            i += 1
        return name

    def _new(self) -> None:
        if not self._commit_current():
            return
        p = Profile(self._unique("Neues Profil"), 210.0, 297.0, safety_mm=4.0)
        self.store.save(p)
        self._reload(p.name)

    def _duplicate(self) -> None:
        if self.current is None or not self._commit_current():
            return
        p = deepcopy(self.current)
        p.builtin = False
        p.name = self._unique(f"{self.current.name} – Kopie")
        self.store.save(p)
        self._reload(p.name)

    def _delete(self) -> None:
        if self.current is None or self.current.builtin:
            return
        if QMessageBox.question(self, "Profil löschen", f"Profil „{self.current.name}“ löschen?") != QMessageBox.StandardButton.Yes:
            return
        self.store.delete(self.current.name)
        self.dirty = False
        self.current = None
        self._reload()

    def _import(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Profil importieren", "", "Profil (*.json)")
        if not path:
            return
        try:
            p = load_profile(Path(path))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            QMessageBox.warning(self, "Import fehlgeschlagen", str(exc))
            return
        p.name = self._unique(p.name)
        self.store.save(p)
        self._reload(p.name)

    def _export(self) -> None:
        if self.current is None or not self._commit_current():
            return
        path, _ = QFileDialog.getSaveFileName(self, "Profil exportieren", f"{self.current.name}.json", "Profil (*.json)")
        if path:
            save_profile(self.current, Path(path))

    def _accept(self) -> None:
        if self._commit_current():
            self.accept()
