"""Controls for corrections and filters: for all photos and per photo."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from ..core.adjust import FILTERS, Adjust
from .adjusted import adjusted
from .theme import muted_style

SLIDERS = (
    ("brightness", "Helligkeit"),
    ("contrast", "Kontrast"),
    ("saturation", "Sättigung"),
    ("warmth", "Wärme"),
)


class AdjustPanel(QWidget):
    """Filter, strength, automatic correction and four sliders.

    ``changed`` is emitted when a value is set (sliders: on release)."""

    changed = Signal(object)  # Adjust

    def __init__(self, parent=None, live: bool = False):
        super().__init__(parent)
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        self.filter = QComboBox()
        for key, label in FILTERS.items():
            self.filter.addItem(label, key)
        self.amount = QSlider(Qt.Orientation.Horizontal)
        self.amount.setRange(0, 100)
        self.amount.setValue(100)
        self.amount_label = QLabel("100 %")
        self.auto = QCheckBox("Auto-Korrektur (Tonwert, Weißabgleich)")
        grid.addWidget(QLabel("Filter"), 0, 0)
        grid.addWidget(self.filter, 0, 1, 1, 2)
        grid.addWidget(QLabel("Stärke"), 1, 0)
        grid.addWidget(self.amount, 1, 1)
        grid.addWidget(self.amount_label, 1, 2)
        grid.addWidget(self.auto, 2, 0, 1, 3)
        self.sliders: dict[str, QSlider] = {}
        self.labels: dict[str, QLabel] = {}
        for row, (name, label) in enumerate(SLIDERS, start=3):
            s = QSlider(Qt.Orientation.Horizontal)
            s.setRange(-100, 100)
            s.setPageStep(10)
            s.setTracking(live)
            v = QLabel("0")
            v.setMinimumWidth(32)
            v.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            s.sliderMoved.connect(lambda val, lab=v: lab.setText(f"{val:+d}" if val else "0"))
            s.valueChanged.connect(self._emit)
            grid.addWidget(QLabel(label), row, 0)
            grid.addWidget(s, row, 1)
            grid.addWidget(v, row, 2)
            self.sliders[name] = s
            self.labels[name] = v
        self.reset = QPushButton("Zurücksetzen")
        grid.addWidget(self.reset, len(SLIDERS) + 3, 0, 1, 3)
        grid.setColumnStretch(1, 1)
        self.amount.setTracking(live)
        self.amount.sliderMoved.connect(lambda v: self.amount_label.setText(f"{v} %"))
        self.amount.valueChanged.connect(self._emit)
        self.filter.activated.connect(self._emit)
        self.auto.toggled.connect(self._emit)
        self.reset.clicked.connect(lambda: (self.set_adjust(Adjust()), self.changed.emit(Adjust())))
        self._update_enabled()

    def adjust(self) -> Adjust:
        return Adjust(
            *(float(self.sliders[n].value()) for n, _ in SLIDERS),
            self.auto.isChecked(),
            self.filter.currentData(),
            float(self.amount.value()),
        )

    def set_adjust(self, adj: Adjust) -> None:
        widgets = [self.filter, self.amount, self.auto, *self.sliders.values()]
        for w in widgets:
            w.blockSignals(True)
        self.filter.setCurrentIndex(max(0, self.filter.findData(adj.filter)))
        self.amount.setValue(int(adj.amount))
        self.amount_label.setText(f"{int(adj.amount)} %")
        self.auto.setChecked(adj.auto)
        for name, _ in SLIDERS:
            v = int(getattr(adj, name))
            self.sliders[name].setValue(v)
            self.labels[name].setText(f"{v:+d}" if v else "0")
        for w in widgets:
            w.blockSignals(False)
        self._update_enabled()

    def _update_enabled(self) -> None:
        on = self.filter.currentData() != "none"
        self.amount.setEnabled(on)
        self.amount_label.setEnabled(on)

    def _emit(self, *_):
        self._update_enabled()
        for name, _ in SLIDERS:
            v = self.sliders[name].value()
            self.labels[name].setText(f"{v:+d}" if v else "0")
        self.amount_label.setText(f"{self.amount.value()} %")
        self.changed.emit(self.adjust())


class PhotoAdjustDialog(QDialog):
    """Corrections for one photo, with a before/after preview."""

    def __init__(self, image, name: str, own: Adjust, base: Adjust, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Foto korrigieren – {name}")
        self._image = image
        self._base = base
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        self.before = QLabel()
        self.after = QLabel()
        for title, lab in (("Original", self.before), ("Mit Korrektur", self.after)):
            col = QVBoxLayout()
            t = QLabel(title)
            t.setStyleSheet(muted_style())
            col.addWidget(t)
            lab.setFixedSize(300, 300)
            lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
            col.addWidget(lab)
            row.addLayout(col)
        lay.addLayout(row)
        self.panel = AdjustPanel(self, live=True)
        self.panel.set_adjust(own)
        lay.addWidget(self.panel)
        if not base.neutral:
            note = QLabel(f"Dazu kommt die Korrektur für alle Fotos: {base.describe()}. "
                          "Ein Filter hier ersetzt den gemeinsamen Filter für dieses Foto.")
            note.setWordWrap(True)
            note.setStyleSheet(muted_style())
            lay.addWidget(note)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Übernehmen")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Abbrechen")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._small = None
        if image is not None:
            self._small = image.scaled(300, 300, Qt.AspectRatioMode.KeepAspectRatio,
                                       Qt.TransformationMode.SmoothTransformation)
            self.before.setPixmap(QPixmap.fromImage(self._small))
        self.panel.changed.connect(self._preview)
        self._preview()

    def own(self) -> Adjust:
        return self.panel.adjust()

    def _preview(self, *_):
        if self._small is None:
            self.after.setText("Vorschau lädt …")
            return
        img = adjusted(self._small, self._base.combine(self.own()))
        self.after.setPixmap(QPixmap.fromImage(img))
