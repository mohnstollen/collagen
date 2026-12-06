"""Dialogs around the automatic pre-selection."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QMessageBox,
    QSpinBox,
    QVBoxLayout,
)

from ..core.selection import average_size_cm
from .theme import muted_style


class AutoSelectDialog(QDialog):
    """How many photos, and which rules, for the automatic selection."""

    def __init__(self, total: int, default: int, width_mm: float, height_mm: float, rated: bool, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Automatisch auswählen")
        self.setMinimumWidth(440)
        self._w, self._h = width_mm, height_mm
        lay = QVBoxLayout(self)
        intro = QLabel(
            f"Aus den {total} Fotos im Fotopool werden die passenden für die Collage gewählt. "
            "Die übrigen bleiben im Fotopool und lassen sich jederzeit hineinziehen."
        )
        intro.setWordWrap(True)
        lay.addWidget(intro)
        form = QFormLayout()
        self.count = QSpinBox()
        self.count.setRange(1, max(1, total))
        self.count.setValue(min(default, total))
        form.addRow("Anzahl Fotos", self.count)
        lay.addLayout(form)
        self.size_label = QLabel()
        self.size_label.setStyleSheet(muted_style())
        lay.addWidget(self.size_label)
        self.series = QCheckBox("Von Serien und Dubletten nur das beste Foto")
        self.flagged = QCheckBox("Unscharfe und fehlbelichtete Fotos auslassen")
        self.spread = QCheckBox("Über die Aufnahmezeit verteilen (ganzer Ausflug statt nur ein Moment)")
        for c in (self.series, self.flagged, self.spread):
            c.setChecked(True)
            lay.addWidget(c)
        if not rated:
            note = QLabel("Die Fotoanalyse läuft noch – Serien und Unschärfe werden erst danach berücksichtigt.")
            note.setWordWrap(True)
            note.setStyleSheet(muted_style())
            lay.addWidget(note)
        hint = QLabel("Hauptbilder (★) sind immer dabei.")
        hint.setStyleSheet(muted_style())
        lay.addWidget(hint)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Auswählen")
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText("Abbrechen")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.count.valueChanged.connect(self._update)
        self._update()

    def _update(self, *_):
        cm = average_size_cm(self._w, self._h, self.count.value())
        self.size_label.setText(f"Jedes Foto wird im Schnitt etwa {cm:.0f} × {cm:.0f} cm groß.")


def confirm_many(parent, n: int, width_mm: float, height_mm: float, suggested: int) -> str:
    """Ask before putting a lot of photos into one collage.

    Returns ``"all"``, ``"select"`` or ``"cancel"``.
    """
    cm = average_size_cm(width_mm, height_mm, n)
    box = QMessageBox(parent)
    box.setWindowTitle("Sehr viele Fotos")
    box.setIcon(QMessageBox.Icon.Warning)
    box.setText(f"{n} Fotos in einer Collage?")
    box.setInformativeText(
        f"Jedes Foto wäre im Schnitt nur etwa {cm:.0f} × {cm:.0f} cm groß – auf einem Kalenderblatt "
        f"wirken meist etwa {suggested} Fotos am besten.\n\n"
        f"„Automatisch auswählen“ nimmt die besten {suggested} (je Serie das beste, über die "
        "Aufnahmezeit verteilt); die übrigen bleiben im Fotopool."
    )
    sel = box.addButton("Automatisch auswählen …", QMessageBox.ButtonRole.AcceptRole)
    allb = box.addButton(f"Trotzdem alle {n}", QMessageBox.ButtonRole.DestructiveRole)
    box.addButton("Abbrechen", QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(sel)
    box.exec()
    if box.clickedButton() is sel:
        return "select"
    if box.clickedButton() is allb:
        return "all"
    return "cancel"
