"""Start the GUI."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from ..core.project import FILE_SUFFIX
from .mainwindow import MainWindow
from .theme import apply_theme
from .watchdog import Watchdog


def run(argv: list[str]) -> int:
    app = QApplication.instance() or QApplication([sys.argv[0]])
    app.setApplicationName("Collagen")
    app.setOrganizationName("collagen")
    app.setDesktopFileName(os.environ.get("FLATPAK_ID", "collagen"))  # Wayland: Symbol aus dem .desktop
    install_translations(app)
    app.setWindowIcon(QIcon(str(Path(__file__).resolve().parents[1] / "data" / "collagen.svg")))
    app._watchdog = Watchdog(app)  # notes where the program hangs, if it ever does
    win = MainWindow()
    mode = str(win.settings.value("theme", "system"))
    if mode != "system":
        apply_theme(mode)
    win.show()
    win.offer_recovery()
    open_args(win, [Path(a) for a in argv if not a.startswith("-")])
    return app.exec()


def install_translations(app) -> None:
    """German labels for Qt's own buttons and dialogs (Ja/Nein, Abbrechen …)."""
    tr = QTranslator(app)
    folder = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    if tr.load(QLocale(QLocale.Language.German), "qtbase", "_", folder):
        app.installTranslator(tr)


def open_args(win: MainWindow, paths: list[Path]) -> None:
    """``collagen ORDNER`` opens a folder, ``collagen projekt.collagen`` a project,
    ``collagen foto1.jpg foto2.jpg`` (e.g. from gThumb "Öffnen mit") adds photos."""
    paths = [p.expanduser().resolve() for p in paths if p.exists()]
    if not paths:
        return
    if len(paths) == 1 and paths[0].suffix == FILE_SUFFIX:
        win.open_project(paths[0])
    elif len(paths) == 1 and paths[0].is_dir():
        win.open_folder(paths[0])
    else:
        win._import(paths, use=True)  # e.g. photos chosen in gThumb ("Öffnen mit")
        win.undo.clear()
