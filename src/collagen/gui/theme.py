"""Colours that stay readable in light and dark desktop themes."""

from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication


def is_dark() -> bool:
    app = QApplication.instance()
    if app is None:
        return False
    return app.palette().color(QPalette.ColorRole.Window).lightness() < 128


def warn_color() -> str:
    """Orange for hints: light on dark themes, dark on light themes."""
    return "#ffb454" if is_dark() else "#a15c00"


def muted_color() -> str:
    """Secondary text (hints, details)."""
    return "#a8adb5" if is_dark() else "#5f6368"


def muted_style(size_pt: float | None = None) -> str:
    s = f"color: {muted_color()};"
    if size_pt:
        s += f" font-size: {size_pt}pt;"
    return s


def unused_overlay() -> QColor:
    """Veil over thumbnails of photos that are not in the collage."""
    return QColor(30, 30, 30, 150) if is_dark() else QColor(255, 255, 255, 150)
