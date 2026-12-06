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


THEMES = {"system": "Wie das System", "light": "Hell", "dark": "Dunkel"}
_system: dict = {}


def _palette(dark: bool):
    p = QPalette()
    R = QPalette.ColorRole
    G = QPalette.ColorGroup
    if dark:
        base, window, text, button = QColor("#1e1f22"), QColor("#2b2d31"), QColor("#e6e6e6"), QColor("#36383d")
        hl, link, mid = QColor("#3d7eff"), QColor("#7aa7ff"), QColor("#55585e")
        disabled = QColor("#7d8187")
    else:
        base, window, text, button = QColor("#ffffff"), QColor("#f1f1f3"), QColor("#1d1d1f"), QColor("#e9e9ec")
        hl, link, mid = QColor("#1f6feb"), QColor("#0b57d0"), QColor("#c3c4c8")
        disabled = QColor("#9a9ca1")
    p.setColor(R.Window, window)
    p.setColor(R.WindowText, text)
    p.setColor(R.Base, base)
    p.setColor(R.AlternateBase, window)
    p.setColor(R.ToolTipBase, window)
    p.setColor(R.ToolTipText, text)
    p.setColor(R.PlaceholderText, disabled)
    p.setColor(R.Text, text)
    p.setColor(R.Button, button)
    p.setColor(R.ButtonText, text)
    p.setColor(R.BrightText, QColor("#ff5c5c"))
    p.setColor(R.Highlight, hl)
    p.setColor(R.HighlightedText, QColor("white"))
    p.setColor(R.Link, link)
    p.setColor(R.Mid, mid)
    p.setColor(R.Dark, mid.darker(130))
    p.setColor(R.Light, button.lighter(130))
    for role in (R.WindowText, R.Text, R.ButtonText):
        p.setColor(G.Disabled, role, disabled)
    return p


def apply_theme(mode: str) -> None:
    """Switch the whole app between the system look and a light or dark design."""
    app = QApplication.instance()
    if app is None:
        return
    if not _system:
        _system["style"] = app.style().name()
        _system["palette"] = QPalette(app.palette())
    if mode in ("light", "dark"):
        app.setStyle("Fusion")
        app.setPalette(_palette(mode == "dark"))
    else:
        app.setStyle(_system["style"])
        app.setPalette(_system["palette"])
