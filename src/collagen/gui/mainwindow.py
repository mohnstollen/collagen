"""Main window: photo pool, canvas, settings panel, undo, files, export."""

from __future__ import annotations

import html
import json
import os
import threading
import time
from copy import deepcopy
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEventLoop, QFileSystemWatcher, QSettings, QSize, Qt, QTimer
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QIcon,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPixmap,
    QUndoCommand,
    QUndoStack,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDockWidget,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..core.analysis import AnalysisCache, assess, measure_many
from ..core.archive import Archive
from ..core.calendar import (
    PAGE_COUNT,
    PAGE_NAMES,
    SHORT_NAMES,
    Calendar,
    build_calendar,
    export_calendar,
    export_summary,
    load_document,
    page_stem,
)
from ..core.adjust import Adjust
from ..core.deco import DECO
from ..core.palette import SEASON, dominant_colors, suggestions
from ..core.styles import StyleStore, apply_template
from ..core.layout import FREE_KINDS, KIND_LABELS, KINDS, Layout, suggest
from ..core.shapes import CUSTOM_SUFFIXES, SHAPES, ShapeSpec, check_custom
from ..core.photos import expand_paths, scan_folder
from ..core.profiles import ProfileStore
from ..core.project import FILE_SUFFIX, Project, read_infos
from ..core.render import Crop, export, proof_region, proof_sheet
from ..core.selection import MANY_PHOTOS, auto_select, similar_photos, suggested_count
from .calendarui import NewCalendarDialog, OverviewDialog, PageBar
from .canvas import STATUS_COLORS, STATUS_LABELS, CanvasView
from .pool import THUMB, THUMB_MAX, THUMB_MIN, PhotoPool
from .profiledialog import ProfileDialog
from .selectdialog import AutoSelectDialog, confirm_many
from .adjustui import AdjustPanel, PhotoAdjustDialog
from .adjusted import qimage_to_array
from .theme import THEMES, apply_theme, muted_style, warn_color
from .proxies import ProxyCache
from .thumbs import crop_source, layout_pixmap
from .workers import run_async

APP_TITLE = "Collagen"
AUTOSAVE_MS = 60_000


def recovery_path() -> Path:
    """Where unsaved changes are kept in case Collagen does not close normally."""
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(Path.home(), ".local", "state")
    return Path(base) / "collagen" / "wiederherstellung.collagen"


class SnapshotCommand(QUndoCommand):
    """Undo step that stores the complete project state before and after a change."""

    def __init__(self, window: "MainWindow", text: str, before: dict, after: dict, merge_id: int = -1):
        super().__init__(text)
        self.window, self.before, self.after, self._merge_id = window, before, after, merge_id
        self._first = True

    def id(self) -> int:
        return self._merge_id

    def mergeWith(self, other: QUndoCommand) -> bool:
        if not isinstance(other, SnapshotCommand) or other.id() != self.id() or self.id() < 0:
            return False
        self.after = other.after
        return True

    def redo(self) -> None:
        if self._first:  # the change has already been applied
            self._first = False
            return
        self.window.restore_state(self.after)

    def undo(self) -> None:
        self.window.restore_state(self.before)


def color_button(color: str) -> QPushButton:
    b = QPushButton()
    b.setFixedWidth(60)
    set_button_color(b, color)
    return b


def set_button_color(b: QPushButton, color: str) -> None:
    b.setStyleSheet(f"background-color: {color}; border: 1px solid #777; min-height: 20px;")
    b.setProperty("color", color)


def mm_spin(maximum: float = 100.0, step: float = 0.5) -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setRange(0.0, maximum)
    s.setDecimals(1)
    s.setSingleStep(step)
    s.setSuffix(" mm")
    s.setKeyboardTracking(False)
    return s


MERGE_CROP, MERGE_GAP, MERGE_MARGIN, MERGE_BORDER, MERGE_RADIUS, MERGE_ANGLE, MERGE_TH, MERGE_QUALITY, MERGE_BLUR = range(1, 10)
MERGE_ADJUST = 20


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.settings = QSettings("collagen", "collagen")
        self.store = ProfileStore()
        self.styles = StyleStore()
        self.proxies = ProxyCache(self)
        self.thumbs = ProxyCache(self, size=320, max_bytes=200_000_000)  # page previews
        self.project = Project()
        self.calendar: Calendar | None = None
        last_profile = self.settings.value("profile", "")
        p = self.store.get(last_profile) if last_profile else None
        if p:
            self.project.profile = p
        self.infos: dict = {}
        self.metrics: dict = {}
        self.ratings: dict = {}
        self._analysis_running = False
        self._analysis_queue: set = set()
        try:
            self.analysis_cache: AnalysisCache | None = AnalysisCache()
        except Exception:  # noqa: BLE001 - analysis still works without cache
            self.analysis_cache = None
        self.project_path: Path | None = None
        self.suggestions: list[Layout] = []
        self.suggestion_paths: list[Path] = []
        self._layout_gen = 0
        self._layout_running = False
        self._pending_cmd: SnapshotCommand | None = None
        self._ignored_files: set[Path] = set()
        self._watcher = QFileSystemWatcher(self)
        self._watcher.directoryChanged.connect(lambda _p: self._watch_timer.start())
        self._watch_timer = QTimer(self, singleShot=True, interval=800)
        self._watch_timer.timeout.connect(self._check_folder)
        self._thumb_timer = QTimer(self, singleShot=True, interval=300)
        self._thumb_timer.timeout.connect(self._refresh_suggestion_thumbs)
        self._autosave_timer = QTimer(self, interval=AUTOSAVE_MS)
        self._autosave_timer.timeout.connect(self.autosave)
        self._autosave_timer.start()
        self._autosaved_at: int | None = None  # undo index of the last autosave

        self.undo = QUndoStack(self)
        self.undo.cleanChanged.connect(lambda _c: self._update_title())

        self.canvas = CanvasView(self.proxies)
        self.pool = PhotoPool(self.proxies)
        self.page_bar = PageBar(self.thumbs)
        self._archive_panel = None  # tab "Beste Fotos", once an archive is open
        self._build_ui()
        self._build_menus()
        self._connect()
        self._fill_styles()
        self._apply_theme()
        self._sync_controls()
        self._refresh_all()
        geo = self.settings.value("geometry")
        if geo:
            self.restoreGeometry(geo)
        else:
            screen = self.screen().availableGeometry() if self.screen() is not None else None
            if screen is not None and (screen.width() < 1400 or screen.height() < 900):
                self.resize(screen.width(), screen.height())  # small screen (1366 × 768): all of it
            else:
                self.resize(1400, 900)
        state = self.settings.value("windowState")
        if state:
            self.restoreState(state)  # widths of the side bars, settings bar shown or not
        self._update_title()

    # ================================================================ UI
    def _build_ui(self) -> None:
        # centre: canvas
        self.empty_hint = QLabel(
            "<h2>Fotos hierher ziehen</h2>"
            "<p>Ordner oder Fotos aus dem Dateimanager ins Fenster ziehen,<br>"
            "oder <b>Datei → Ordner öffnen …</b> (Strg+O).</p>"
        )
        self.empty_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_hint.setStyleSheet("color: #f2f2f2;")

        centre = QWidget()
        cl = QVBoxLayout(centre)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)
        cl.addWidget(self.page_bar)
        self.page_warn = QLabel()
        self.page_warn.setWordWrap(True)
        self.page_warn.setContentsMargins(8, 3, 8, 3)
        cl.addWidget(self.page_warn)
        cl.addWidget(self.canvas, 1)
        self.page_bar.hide()
        self.page_warn.hide()
        self.setCentralWidget(centre)
        self.empty_hint.setParent(self.canvas)

        # left: pool
        pool_box = QWidget()
        pl = QVBoxLayout(pool_box)
        pl.setContentsMargins(4, 4, 4, 4)
        self.pool_label = QLabel()
        self.order_combo = QComboBox()
        self.order_combo.addItem("Aufnahmedatum", "date")
        self.order_combo.addItem("Dateiname", "name")
        self.order_combo.addItem("Kopierreihenfolge", "mtime")
        self.order_combo.addItem("Qualität (beste zuerst)", "quality")
        self.collapse_series = QCheckBox("Serien zusammenfassen")
        self.collapse_series.setToolTip("Von ähnlichen Fotos nur das beste anzeigen")
        orow = QHBoxLayout()
        orow.addWidget(QLabel("Reihenfolge:"))
        orow.addWidget(self.order_combo, 1)
        pl.addWidget(self.pool_label)
        pl.addLayout(orow)
        srow = QHBoxLayout()
        srow.addWidget(self.collapse_series)
        srow.addStretch(1)
        srow.addWidget(QLabel("Größe:"))
        self.thumb_size = QSlider(Qt.Orientation.Horizontal)
        self.thumb_size.setRange(THUMB_MIN, THUMB_MAX)
        self.thumb_size.setSingleStep(20)
        self.thumb_size.setPageStep(40)
        self.thumb_size.setMaximumWidth(110)
        self.thumb_size.setToolTip("Größe der Vorschaubilder im Fotopool (auch Strg+Mausrad im Pool). "
                                   "Für große Bilder die Pool-Leiste breiter ziehen. Ganz groß: Foto anklicken "
                                   "und Leertaste.")
        srow.addWidget(self.thumb_size)
        pl.addLayout(srow)
        pl.addWidget(self.pool, 1)
        brow = QHBoxLayout()
        self.add_all_btn = QPushButton("Alle in die Collage")
        self.auto_btn = QPushButton("Auswählen …")
        self.auto_btn.setToolTip("Automatisch die besten N Fotos wählen: je Serie das beste, "
                                 "ohne unscharfe, über die Aufnahmezeit verteilt")
        self.clear_btn = QPushButton("Collage leeren")
        brow.addWidget(self.add_all_btn)
        brow.addWidget(self.auto_btn)
        brow.addWidget(self.clear_btn)
        pl.addLayout(brow)
        self.pool_hint = QLabel(
            "Fotos auf die Collage ziehen: hinzufügen · mit Strg auf ein Foto: ersetzen · "
            "Doppelklick: in die Collage / heraus · Leertaste: groß anzeigen"
        )
        self.pool_hint.setWordWrap(True)
        pl.addWidget(self.pool_hint)
        # the left side bar: the pool, or the best photos of the archive on the NAS –
        # from both straight onto the collage, no second window in the way
        self.photo_tabs = QTabWidget()
        self.photo_tabs.setDocumentMode(True)
        self.pool_tab = pool_box
        self.photo_tabs.addTab(pool_box, "Fotopool")
        self.archive_tab = QWidget()
        al = QVBoxLayout(self.archive_tab)
        al.setContentsMargins(0, 0, 0, 0)
        self.archive_hint = QWidget()
        hl = QVBoxLayout(self.archive_hint)
        msg = QLabel("Hier erscheinen die besten Fotos aus dem Fotoarchiv auf dem NAS – nach Jahr, Monat oder "
                     "Ordner, mit KI-Note, Gesichtern und Suche. Von hier direkt auf die Collage ziehen.")
        msg.setWordWrap(True)
        hl.addWidget(msg)
        choose = QPushButton("Fotoarchiv wählen …")
        choose.clicked.connect(self.archive_browser)
        hl.addWidget(choose)
        hl.addStretch(1)
        al.addWidget(self.archive_hint)
        self.photo_tabs.addTab(self.archive_tab, "Beste Fotos")
        self.photo_tabs.setTabToolTip(0, "Die Fotos des Projekts (Strg+B wechselt)")
        self.photo_tabs.setTabToolTip(1, "Beste Fotos aus dem Fotoarchiv auf dem NAS (Strg+B wechselt)")
        bar = self.photo_tabs.tabBar()
        bar.setChangeCurrentOnDrag(True)  # dragging over a tab opens it: from the best photos into the pool
        bar.setAcceptDrops(True)
        self.photo_tabs.currentChanged.connect(self._on_photo_tab)
        dock_l = QDockWidget("Fotos", self)
        self.pool_dock = dock_l
        dock_l.setObjectName("pool")
        dock_l.setWidget(self.photo_tabs)
        dock_l.setTitleBarWidget(QWidget())  # the tabs say what it is; the height is for the photos
        dock_l.setFeatures(QDockWidget.DockWidgetFeature.NoDockWidgetFeatures)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock_l)
        dock_l.setMinimumWidth(290)

        # right: settings
        panel = QWidget()
        rl = QVBoxLayout(panel)

        self.g_cal = QGroupBox("Kalender")
        kf = QVBoxLayout(self.g_cal)
        nav = QHBoxLayout()
        self.prev_btn = QPushButton("◀")
        self.next_btn = QPushButton("▶")
        for b in (self.prev_btn, self.next_btn):
            b.setFixedWidth(36)
        self.prev_btn.setToolTip("Vorherige Seite (Strg+Bild auf)")
        self.next_btn.setToolTip("Nächste Seite (Strg+Bild ab)")
        self.page_label = QLabel()
        self.page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        nav.addWidget(self.prev_btn)
        nav.addWidget(self.page_label, 1)
        nav.addWidget(self.next_btn)
        kf.addLayout(nav)
        self.chk_dupes = QCheckBox("Doppelte Fotos melden")
        self.chk_dupes.setToolTip("Warnen, wenn ein Foto auf mehreren Seiten vorkommt")
        kf.addWidget(self.chk_dupes)
        crow2 = QHBoxLayout()
        self.overview_btn = QPushButton("Gesamtvorschau")
        self.cal_export_btn = QPushButton("Kalender exportieren …")
        crow2.addWidget(self.overview_btn)
        crow2.addWidget(self.cal_export_btn)
        kf.addLayout(crow2)
        rl.addWidget(self.g_cal)
        self.g_cal.hide()

        g_fmt = QGroupBox("Format")
        f = QFormLayout(g_fmt)
        self.profile_combo = QComboBox()
        self.profile_btn = QPushButton("Profile verwalten …")
        self.profile_info = QLabel()

        self.chk_guides = QCheckBox("Hilfslinien")
        self.chk_zones = QCheckBox("Sperrzonen")
        self.chk_ampel = QCheckBox("Ampel")
        for c in (self.chk_guides, self.chk_zones, self.chk_ampel):
            c.setChecked(True)
        guides = QHBoxLayout()
        guides.addWidget(self.chk_guides)
        guides.addWidget(self.chk_zones)
        guides.addWidget(self.chk_ampel)
        f.addRow(self.profile_combo)
        f.addRow(self.profile_info)
        f.addRow(self.profile_btn)
        f.addRow(guides)
        rl.addWidget(g_fmt)

        g_lay = QGroupBox("Layout")
        lf = QFormLayout(g_lay)
        self.kind_combo = QComboBox()
        for key in ("auto",) + KINDS:
            self.kind_combo.addItem(KIND_LABELS[key], key)
        self.kind_combo.insertSeparator(4)
        self.shape_combo = QComboBox()
        for key, label in SHAPES.items():
            self.shape_combo.addItem(label, key)
        self.shape_text = QLineEdit()
        self.shape_text.setPlaceholderText("z. B. 2027 oder einen Namen")
        self.shape_text.setMaxLength(12)
        self.angle_spin = QSpinBox()
        self.angle_spin.setRange(0, 30)
        self.angle_spin.setSuffix("°")
        self.angle_spin.setKeyboardTracking(False)
        self.columns_spin = QSpinBox()
        self.columns_spin.setRange(0, 12)
        self.columns_spin.setSpecialValueText("automatisch")
        self.keep_order = QCheckBox("Reihenfolge beibehalten")
        self.shuffle_btn = QPushButton("Neu würfeln")
        self.shuffle_btn.setToolTip("Andere Layout-Vorschläge (R)")
        self.free_btn = QPushButton("Freiform")
        self.free_btn.setCheckable(True)
        self.free_btn.setToolTip("Fotos frei verschieben, skalieren und drehen (F). "
                                 "Bearbeitete Fotos behalten ihren Platz beim Neu-Würfeln.")
        self.sugg_list = QListWidget()
        self.sugg_list.setViewMode(QListWidget.ViewMode.IconMode)
        self.sugg_list.setIconSize(QSize(96, 96))
        self.sugg_list.setGridSize(QSize(106, 112))
        self.sugg_list.setMovement(QListWidget.Movement.Static)
        self.sugg_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.sugg_list.setFixedHeight(240)
        self.layout_busy = QLabel("")

        lf.addRow("Art", self.kind_combo)
        self.columns_label = QLabel("Spalten")
        lf.addRow(self.columns_label, self.columns_spin)
        self.shape_label = QLabel("Form")
        lf.addRow(self.shape_label, self.shape_combo)
        self.shape_text_label = QLabel("Text")
        lf.addRow(self.shape_text_label, self.shape_text)
        self.angle_label = QLabel("Drehung bis")
        lf.addRow(self.angle_label, self.angle_spin)
        lf.addRow(self.keep_order)
        frow = QHBoxLayout()
        frow.addWidget(self.shuffle_btn)
        frow.addWidget(self.free_btn)
        lf.addRow(frow)
        lf.addRow(QLabel("Vorschläge:"))
        lf.addRow(self.sugg_list)
        lf.addRow(self.layout_busy)
        rl.addWidget(g_lay)

        g_sty = QGroupBox("Gestaltung")
        sf = QFormLayout(g_sty)
        self.style_combo = QComboBox()
        self.style_combo.setToolTip("Stilvorlage: Abstände, Rahmen, Schatten, Deko, Hintergrund und Filter auf einmal")
        self.style_save_btn = QPushButton("Speichern …")
        self.style_save_btn.setToolTip("Die aktuelle Gestaltung als eigene Vorlage speichern")
        self.style_del_btn = QPushButton("Löschen")
        srow = QHBoxLayout()
        srow.addWidget(self.style_save_btn)
        srow.addWidget(self.style_del_btn)
        sf.addRow("Vorlage", self.style_combo)
        sf.addRow("", srow)
        self.gap = mm_spin(50)
        self.margin = mm_spin(80)
        self.border = mm_spin(30, 0.5)
        self.border_color = color_button("#ffffff")
        self.radius = mm_spin(50)
        self.shadow = QCheckBox("Schatten")
        self.deco_combo = QComboBox()
        for key, label in DECO.items():
            self.deco_combo.addItem(label, key)
        self.deco_combo.setToolTip("Klebebandstreifen oder Pinnnadeln auf den Fotos (nicht bei Formen wie Herz)")
        self.smart_crop = QCheckBox("Gesichter im Bild halten (Smart Crop)")
        self.smart_crop.setToolTip(
            "Erkannte Gesichter bestimmen den Bildausschnitt und das Layout vermeidet Felder,\n"
            "die Gesichter abschneiden würden. Von Hand verschobene Ausschnitte bleiben, wie sie sind."
        )
        brow = QHBoxLayout()
        brow.addWidget(self.border)
        brow.addWidget(self.border_color)
        self.bg_kind = QComboBox()
        for label, key in (("Farbe", "color"), ("Verlauf", "gradient"), ("Eigenes Bild", "image"), ("Unschärfe aus Foto", "blur")):
            self.bg_kind.addItem(label, key)
        self.bg_color = color_button("#ffffff")
        self.bg_color2 = color_button("#dddddd")
        self.bg_angle = QSpinBox()
        self.bg_angle.setRange(0, 359)
        self.bg_angle.setSuffix("°")
        self.bg_angle.setKeyboardTracking(False)
        self.bg_image_btn = QPushButton("Bild wählen …")
        self.bg_blur_btn = QPushButton("Foto des gewählten Felds verwenden")
        self.palette_btn = QPushButton("Farben aus den Fotos …")
        self.palette_btn.setToolTip("Hintergrund-, Verlaufs- und Rahmenfarben, die zu den Fotos passen,\n"
                                    "und Farben der Jahreszeit (im Kalender)")
        crow = QHBoxLayout()
        crow.addWidget(self.bg_color)
        crow.addWidget(self.bg_color2)
        crow.addWidget(self.bg_angle)
        sf.addRow("Abstand", self.gap)
        sf.addRow("Außenrand", self.margin)
        sf.addRow("Rahmen", brow)
        sf.addRow("Eckenradius", self.radius)
        sf.addRow(self.shadow)
        sf.addRow("Deko", self.deco_combo)
        sf.addRow(self.smart_crop)
        sf.addRow("Hintergrund", self.bg_kind)
        self.bg_colors_label = QLabel("Farben")
        sf.addRow(self.bg_colors_label, crow)
        sf.addRow(self.bg_image_btn)
        sf.addRow(self.bg_blur_btn)
        sf.addRow(self.palette_btn)
        rl.addWidget(g_sty)

        self.g_adj = QGroupBox("Bildkorrektur (alle Fotos)")
        self.g_adj.setToolTip("Einheitlicher Filter und Korrektur für alle Fotos – im Kalender für alle Seiten.\n"
                              "Einzelne Fotos: Rechtsklick → „Foto korrigieren …“")
        al = QVBoxLayout(self.g_adj)
        self.adjust_panel = AdjustPanel()
        al.addWidget(self.adjust_panel)
        rl.addWidget(self.g_adj)

        g_amp = QGroupBox("Auflösung")
        af = QFormLayout(g_amp)
        self.ampel_label = QLabel("–")
        self.ampel_label.setWordWrap(True)
        self.th_green = QSpinBox()
        self.th_yellow = QSpinBox()
        for s in (self.th_green, self.th_yellow):
            s.setRange(30, 1200)
            s.setSuffix(" dpi")
            s.setKeyboardTracking(False)
        af.addRow(self.ampel_label)
        af.addRow("Grün ab", self.th_green)
        af.addRow("Gelb ab", self.th_yellow)
        rl.addWidget(g_amp)

        g_exp = QGroupBox("Export")
        ef = QFormLayout(g_exp)
        self.quality = QSpinBox()
        self.quality.setRange(50, 100)
        self.quality.setKeyboardTracking(False)
        self.export_btn = QPushButton("Exportieren …")
        self.export_btn.setStyleSheet("font-weight: bold; padding: 6px;")
        ef.addRow("JPEG-Qualität", self.quality)
        ef.addRow(self.export_btn)
        rl.addWidget(g_exp)
        rl.addStretch()

        scroll = QScrollArea()
        scroll.setWidget(panel)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        dock_r = QDockWidget("Einstellungen", self)
        dock_r.setObjectName("settings")
        dock_r.setWidget(scroll)
        dock_r.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetMovable
                           | QDockWidget.DockWidgetFeature.DockWidgetClosable)
        dock_r.setMinimumWidth(330)
        self.settings_dock = dock_r
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock_r)

        self.status_zoom = QPushButton("ganze Seite")
        self.status_zoom.setFlat(True)
        self.status_zoom.setToolTip(
            "Ansicht: Strg+0 ganze Seite · Strg+1 Druckgröße (100 %) · Strg+Mausrad zoomen · "
            "mittlere Maustaste verschieben"
        )
        self.statusBar().addPermanentWidget(self.status_zoom)
        self.status_ampel = QLabel()
        self.statusBar().addPermanentWidget(self.status_ampel)

    def _build_menus(self) -> None:
        def act(menu, text, slot, shortcut=None):
            a = QAction(text, self)
            if shortcut:
                a.setShortcut(QKeySequence(shortcut))
            a.triggered.connect(slot)
            menu.addAction(a)
            return a

        m = self.menuBar().addMenu("&Datei")
        act(m, "Neues Projekt", self.new_project, QKeySequence.StandardKey.New)
        act(m, "Neuer Kalender …", self.new_calendar, "Ctrl+Shift+N")
        act(m, "Ordner öffnen …", self.open_folder_dialog, "Ctrl+O")
        act(m, "Weiteren Ordner hinzufügen …", self.add_folder_dialog, "Ctrl+Shift+I")
        act(m, "Fotos hinzufügen …", self.add_photos_dialog, "Ctrl+I")
        act(m, "Beste Fotos aus dem Fotoarchiv (Fotopool ↔ Beste Fotos)", self.archive_browser, "Ctrl+B")
        m.addSeparator()
        act(m, "Projekt öffnen …", self.open_project_dialog, "Ctrl+Shift+O")
        act(m, "Projekt speichern", self.save_project, QKeySequence.StandardKey.Save)
        act(m, "Projekt speichern unter …", self.save_project_as, "Ctrl+Shift+S")
        act(m, "Fehlende Dateien neu verknüpfen …", self.relink_dialog)
        m.addSeparator()
        act(m, "Exportieren …", self.export_dialog, "Ctrl+E")
        act(m, "Druckprobe (A4 in Originalgröße) …", self.proof_dialog, "Ctrl+P")
        self.act_cal_export = act(m, "Kalender exportieren (alle Seiten) …", self.export_calendar_dialog, "Ctrl+Shift+E")
        m.addSeparator()
        act(m, "Beenden", self.close, QKeySequence.StandardKey.Quit)

        m = self.menuBar().addMenu("&Bearbeiten")
        a = self.undo.createUndoAction(self, "Rückgängig")
        a.setShortcut(QKeySequence.StandardKey.Undo)
        m.addAction(a)
        a = self.undo.createRedoAction(self, "Wiederholen")
        a.setShortcuts([QKeySequence.StandardKey.Redo, QKeySequence("Ctrl+Y")])
        m.addAction(a)
        m.addSeparator()
        act(m, "Neu würfeln", self.reroll, "R")
        act(m, "Ausschnitt zurücksetzen", self.reset_crop, "0")
        act(m, "Foto aus der Collage nehmen", self.remove_selected_cell, QKeySequence.StandardKey.Delete)
        act(m, "Als Hauptbild markieren (an/aus)", self.toggle_focus_selected, "H")
        act(m, "Feld sperren / entsperren", self.toggle_lock_selected, "L")
        act(m, "Foto korrigieren …", self.adjust_selected, "K")
        act(m, "Foto zuschneiden …", self.trim_selected, "Z")
        self.act_free = act(m, "Freiform: Fotos frei verschieben, skalieren, drehen", self.set_freeform, "F")
        self.act_free.setCheckable(True)
        act(m, "Ganz nach vorne", lambda: self.restack_selected(True), "Ctrl+]")
        act(m, "Ganz nach hinten", lambda: self.restack_selected(False), "Ctrl+[")
        act(m, "Alle Sperren aufheben", self.unlock_all)
        m.addSeparator()
        act(m, "Automatisch auswählen …", self.auto_select_dialog, "Ctrl+Shift+A")
        act(m, "Serien: nur das beste Foto verwenden", self.use_best_of_series)
        act(m, "Unscharfe und fehlbelichtete Fotos nicht verwenden", self.drop_flagged)
        m.addSeparator()
        act(m, "Unbenutzte Fotos aus dem Pool entfernen …", self.remove_unused_dialog)

        m = self.menuBar().addMenu("&Ansicht")
        for chk, text in ((self.chk_guides, "Hilfslinien"), (self.chk_zones, "Sperrzonen"), (self.chk_ampel, "Ampel")):
            a = QAction(text, self, checkable=True)
            a.setChecked(True)
            a.toggled.connect(chk.setChecked)
            chk.toggled.connect(a.setChecked)
            m.addAction(a)
        m.addSeparator()
        a = self.settings_dock.toggleViewAction()
        a.setText("Einstellungen (rechte Leiste)")
        a.setShortcut(QKeySequence("F9"))
        a.setToolTip("Ausblenden, wenn die Collage mehr Platz braucht – z. B. beim Aussuchen der Fotos")
        m.addAction(a)
        act(m, "Fotopool ↔ Beste Fotos", self.archive_browser)
        m.addSeparator()
        act(m, "Ganze Seite", lambda: self.canvas.set_zoom(None), "Ctrl+0")
        act(m, "100 % (Druckgröße)", lambda: self.canvas.set_zoom(1.0), "Ctrl+1")
        act(m, "Vergrößern", lambda: self.canvas.zoom_by(1.25), QKeySequence.StandardKey.ZoomIn)
        act(m, "Verkleinern", lambda: self.canvas.zoom_by(0.8), QKeySequence.StandardKey.ZoomOut)
        m.addSeparator()
        dm = m.addMenu("Design")
        self.theme_group = QActionGroup(self)
        current = str(self.settings.value("theme", "system"))
        for key, label in THEMES.items():
            a = QAction(label, self, checkable=True)
            a.setData(key)
            a.setChecked(key == current)
            a.triggered.connect(lambda _c=False, k=key: self.set_theme(k))
            self.theme_group.addAction(a)
            dm.addAction(a)
        m.addSeparator()
        self.act_overview = act(m, "Gesamtvorschau (Kalender)", self.show_overview, "Ctrl+G")
        self.act_prev = act(m, "Vorherige Seite", lambda: self.step_page(-1), "Ctrl+PgUp")
        self.act_next = act(m, "Nächste Seite", lambda: self.step_page(1), "Ctrl+PgDown")

        m = self.menuBar().addMenu("&Hilfe")
        act(m, "Über Collagen", self.about)

    def _connect(self) -> None:
        c = self.canvas
        c.cropChanged.connect(self._on_crop)
        c.swapRequested.connect(self._on_swap)
        c.moveRequested.connect(self._on_move)
        c.photosDropped.connect(self._on_photos_dropped)
        c.removeRequested.connect(self._remove_cell)
        c.dragHint.connect(
            lambda text: self.statusBar().showMessage(text, 0 if c.swap_source >= 0 or c.freeform else 3000)
            if text else self.statusBar().clearMessage()
        )
        c.filesDropped.connect(self._on_files_dropped)
        c.cellMenuRequested.connect(self._cell_menu)
        c.cellSelected.connect(lambda _i: self._update_ampel())
        c.captionRequested.connect(self.edit_caption)
        c.geometryEdited.connect(self._on_geometry)
        c.zoomChanged.connect(lambda text: self.status_zoom.setText(f"Ansicht: {text}"))
        self.status_zoom.clicked.connect(lambda: self.canvas.set_zoom(None if self.canvas.zoom is not None else 1.0))
        self.pool.toggleUsed.connect(self._toggle_used)
        self.pool.toggleFocus.connect(self._toggle_focus)
        self.pool.removeRequested.connect(self._remove_photos)
        self.pool.removeUnusedRequested.connect(self.remove_unused_dialog)
        self.pool.filesDropped.connect(lambda paths: self._import(paths, use=False))
        self.pool.removeFromCollage.connect(self._remove_cell)
        self.proxies.ready.connect(lambda _p: self._thumb_timer.start())
        self.proxies.failed.connect(lambda p, e: self.statusBar().showMessage(f"Kann {Path(p).name} nicht laden: {e}", 8000))

        self.chk_guides.toggled.connect(lambda v: self._set_view("show_guides", v))
        self.chk_zones.toggled.connect(lambda v: self._set_view("show_zones", v))
        self.chk_ampel.toggled.connect(lambda v: self._set_view("show_ampel", v))
        self.profile_combo.activated.connect(self._on_profile_chosen)
        self.profile_btn.clicked.connect(self.manage_profiles)
        self.kind_combo.activated.connect(self._on_kind)
        self.columns_spin.valueChanged.connect(self._on_columns)
        self.shape_combo.activated.connect(self._on_shape_chosen)
        self.shape_text.editingFinished.connect(self._on_shape)
        self.angle_spin.valueChanged.connect(self._on_angle)
        self.shadow.toggled.connect(lambda v: self._style_change("Schatten", "shadow", v, -1))
        self.deco_combo.activated.connect(lambda _i: self._on_deco())
        self.adjust_panel.changed.connect(self._on_adjust)
        self.smart_crop.toggled.connect(lambda v: self._style_change("Smart Crop", "smart_crop", v, -1))
        self.keep_order.toggled.connect(self._on_keep_order)
        self.order_combo.activated.connect(self._on_order)
        self.collapse_series.toggled.connect(self.pool.set_collapse)
        size = int(self.settings.value("poolThumb", THUMB) or THUMB)
        self.thumb_size.setValue(size)
        self.pool.set_thumb_size(size)
        self._thumb_timer = QTimer(self, singleShot=True, interval=120)  # re-render once the slider rests
        self._thumb_timer.timeout.connect(lambda: self._set_pool_thumb(self.thumb_size.value()))
        self.thumb_size.valueChanged.connect(lambda _v: self._thumb_timer.start())
        self.pool.thumbSizeChanged.connect(self._set_pool_thumb)
        self.pool.previewRequested.connect(self.show_preview)
        self.shuffle_btn.clicked.connect(self.reroll)
        self.free_btn.toggled.connect(lambda v: self.set_freeform(v) if v != self.canvas.freeform else None)
        self.sugg_list.itemClicked.connect(self._on_suggestion)

        self.gap.valueChanged.connect(lambda v: self._style_change("Abstand", "gap_mm", v, MERGE_GAP, relayout=True))
        self.margin.valueChanged.connect(lambda v: self._style_change("Außenrand", "margin_mm", v, MERGE_MARGIN, relayout=True))
        self.border.valueChanged.connect(lambda v: self._style_change("Rahmen", "border_mm", v, MERGE_BORDER))
        self.radius.valueChanged.connect(lambda v: self._style_change("Eckenradius", "radius_mm", v, MERGE_RADIUS))
        self.border_color.clicked.connect(lambda: self._pick_color(self.border_color, "Rahmenfarbe", "border_color"))
        self.bg_kind.activated.connect(self._on_bg_kind)
        self.bg_color.clicked.connect(lambda: self._pick_color(self.bg_color, "Hintergrundfarbe", "bg.color"))
        self.bg_color2.clicked.connect(lambda: self._pick_color(self.bg_color2, "Zweite Verlaufsfarbe", "bg.color2"))
        self.bg_angle.valueChanged.connect(lambda v: self._bg_change("Verlaufsrichtung", "angle", float(v), MERGE_ANGLE))
        self.bg_image_btn.clicked.connect(self._choose_bg_image)
        self.bg_blur_btn.clicked.connect(self._bg_from_selected)
        self.palette_btn.clicked.connect(self.show_palette_menu)
        self.style_combo.activated.connect(lambda _i: self.apply_style_template(self.style_combo.currentData()))
        self.style_save_btn.clicked.connect(self.save_style_template)
        self.style_del_btn.clicked.connect(self.delete_style_template)
        self.th_green.valueChanged.connect(lambda v: self._threshold_change("green", v))
        self.th_yellow.valueChanged.connect(lambda v: self._threshold_change("yellow", v))
        self.quality.valueChanged.connect(lambda v: self.change("JPEG-Qualität", lambda: setattr(self.project, "quality", v), MERGE_QUALITY))
        self.export_btn.clicked.connect(self.export_dialog)
        self.add_all_btn.clicked.connect(lambda: self.add_to_collage(list(self.project.photos)))
        self.auto_btn.clicked.connect(self.auto_select_dialog)
        self.page_bar.pageChosen.connect(self.show_page)
        self.page_bar.photosToPage.connect(self._photos_to_page)
        self.prev_btn.clicked.connect(lambda: self.step_page(-1))
        self.next_btn.clicked.connect(lambda: self.step_page(1))
        self.overview_btn.clicked.connect(self.show_overview)
        self.cal_export_btn.clicked.connect(self.export_calendar_dialog)
        self.chk_dupes.toggled.connect(self._on_check_dupes)
        self.clear_btn.clicked.connect(lambda: self.remove_from_collage(list(self.project.active_photos())))

    # ================================================================ state / undo
    def state(self) -> dict:
        if self.calendar is not None:
            return self.calendar.to_dict()
        return self.project.to_dict()

    def restore_state(self, state: dict) -> None:
        state = deepcopy(state)
        self._layout_gen += 1  # results for the replaced state are stale
        self._layout_running = False
        if state.get("calendar"):
            self.calendar = Calendar.from_dict(state)
            self.project = self.calendar.page
        else:
            self.calendar = None
            self.project = Project.from_dict(state)
        missing = [p for p in self._all_photos() if p not in self.infos]
        if missing:
            infos, _ = read_infos(missing)
            self.infos.update(infos)
        self._watch_current()
        self._sync_controls()
        self._refresh_all()
        self._pending_cmd = None
        self.compute_layout(apply=False)

    def change(self, text: str, fn, merge_id: int = -1, relayout: bool = False, refresh: bool = True) -> None:
        before = self.state()
        fn()
        if self.calendar is not None:  # format and style are the same on every page
            self.calendar.share_from(self.project)
        cmd = SnapshotCommand(self, text, before, self.state(), merge_id)
        self.undo.push(cmd)
        if relayout:
            self._pending_cmd = cmd
            self.compute_layout()
        if refresh:
            self._refresh_all(rebuild=False)

    def set_theme(self, mode: str) -> None:
        """Ansicht → Design: System, Hell oder Dunkel (remembered)."""
        self.settings.setValue("theme", mode)
        apply_theme(mode)
        for a in self.theme_group.actions():
            a.setChecked(a.data() == mode)
        self.pool.set_quality(self.pool._quality)  # repaint thumbnails (veil colour)

    def _set_view(self, attr: str, value: bool) -> None:
        setattr(self.canvas, attr, value)
        self.canvas.refresh()

    # ================================================================ layout
    def compute_layout(self, keep_variant: bool = True, apply: bool = True) -> None:
        """Compute layout suggestions in the background.

        With ``apply`` the chosen variant replaces the cells; without, only the
        suggestion list is refreshed (after opening a project or undoing).
        """
        req, paths = self.project.layout_request(self.infos, self.canvas.faces)
        self._layout_gen += 1
        gen = self._layout_gen
        if not paths:
            self.project.cells = []
            self.suggestions, self.suggestion_paths = [], []
            self._layout_running = False
            self._finish_layout()
            return
        self.layout_busy.setText("Berechne Vorschläge …")
        self._layout_running = apply
        kind, seed = self.project.layout_kind, self.project.seed
        run_async(
            suggest,
            req,
            kind,
            seed,
            8,
            on_done=lambda res: self._on_layouts(gen, res, paths, keep_variant, apply),
            on_error=lambda msg: self.layout_busy.setText(f"Fehler: {msg}"),
        )

    def _on_layouts(self, gen: int, layouts: list[Layout], paths: list[Path], keep_variant: bool, apply: bool) -> None:
        if gen != self._layout_gen:
            return
        self._layout_running = False
        self.suggestions, self.suggestion_paths = layouts, paths
        if not apply:
            self.layout_busy.setText("")
            self._refresh_suggestion_thumbs()
            return
        if layouts:
            v = min(self.project.variant if keep_variant else 0, len(layouts) - 1)
            self.project.variant = v
            self.project.apply_layout(layouts[v], paths)
        self._finish_layout()

    def _finish_layout(self) -> None:
        self.layout_busy.setText("")
        cmd = self._pending_cmd
        if cmd is not None and self.undo.count() and self.undo.command(self.undo.index() - 1) is cmd:
            cmd.after = self.state()
        self._pending_cmd = None
        self._refresh_all()

    def reroll(self) -> None:
        if not self.project.active_photos():
            return
        self.change("Neu würfeln", lambda: self._set_seed(self.project.seed + 1), relayout=True)

    def _set_seed(self, seed: int) -> None:
        self.project.seed = seed
        self.project.variant = 0

    def _on_suggestion(self, item: QListWidgetItem) -> None:
        i = self.sugg_list.row(item)
        if 0 <= i < len(self.suggestions):
            def fn():
                self.project.variant = i
                self.project.apply_layout(self.suggestions[i], self.suggestion_paths)

            self.change("Layout-Vorschlag", fn)
            self.canvas.rebuild()

    def _on_kind(self, _index: int) -> None:
        kind = self.kind_combo.currentData()
        self._update_kind_widgets()
        if kind == "shape" and self.canvas.freeform:
            self.set_freeform(False)

        def fn():
            self.project.layout_kind = kind
            self._set_seed(0)
            if kind in FREE_KINDS:  # loose photos look flat without a shadow
                self.project.style.shadow = True

        self.change("Layout-Art", fn, relayout=True)
        self._sync_controls()

    def _on_shape_chosen(self, *_):
        """Shape combo: "Eigene Form …" asks for an SVG or PNG file."""
        if self.shape_combo.currentData() == "custom":
            path = self.choose_custom_shape()
            if path is None:
                self._sync_shape_combo()
                return
            self._on_shape(path=str(path))
        else:
            self._on_shape()

    def choose_custom_shape(self) -> Path | None:
        pattern = " ".join(f"*{s}" for s in CUSTOM_SUFFIXES)
        file, _ = QFileDialog.getOpenFileName(
            self, "Eigene Form wählen (SVG oder PNG)", self._last_dir(key="lastShapeDir"),
            f"Formen ({pattern})",
        )
        if not file:
            return None
        path = Path(file)
        err = check_custom(path)
        if err:
            QMessageBox.warning(self, "Eigene Form", f"„{path.name}“ lässt sich nicht als Form verwenden:\n{err}\n\n"
                                "Geeignet sind SVG-Dateien und PNGs mit transparentem Hintergrund "
                                "oder einer dunklen Form auf hellem Grund.")
            return None
        self.settings.setValue("lastShapeDir", str(path.parent))
        return path

    def _sync_shape_combo(self) -> None:
        spec = self.project.shape_spec
        self.shape_combo.blockSignals(True)
        i = self.shape_combo.findData("custom")
        self.shape_combo.setItemText(i, f"Eigene Form: {Path(spec.path).stem} …" if spec.path else SHAPES["custom"])
        self.shape_combo.setCurrentIndex(max(0, self.shape_combo.findData(spec.name)))
        self.shape_combo.blockSignals(False)
        self._update_kind_widgets()

    def _on_shape(self, *_, path: str | None = None):
        name = self.shape_combo.currentData()
        if name == "custom" and path is None:
            path = self.project.shape_spec.path
        spec = ShapeSpec(name, self.shape_text.text().strip() or "2027", (path or "") if name == "custom" else "")
        self._update_kind_widgets()
        if spec == self.project.shape_spec:
            return

        def fn():
            self.project.shape_spec = spec
            self.project.variant = 0

        self.change("Form", fn, relayout=self.project.layout_kind == "shape")
        self._sync_shape_combo()

    def _on_angle(self, v: int) -> None:
        if float(v) == self.project.max_angle:
            return
        self.change("Drehung", lambda: setattr(self.project, "max_angle", float(v)), MERGE_ANGLE + 100,
                    relayout=self.project.layout_kind in FREE_KINDS)

    def _on_columns(self, v: int) -> None:
        if v == self.project.columns:
            return

        def fn():
            self.project.columns = v
            self.project.variant = 0

        self.change("Spalten", fn, relayout=self.project.layout_kind == "grid")

    def _on_keep_order(self, v: bool) -> None:
        if v != self.project.keep_order:
            self.change("Reihenfolge beibehalten", lambda: setattr(self.project, "keep_order", v), relayout=True)

    def _on_order(self, _i: int) -> None:
        order = self.order_combo.currentData()
        if order == self.project.order:
            return

        def fn():
            self.project.order = order
            self.project.resort(self.infos, self._scores())

        self.change("Reihenfolge", fn, relayout=self.project.keep_order)
        self._refresh_pool()

    # ================================================================ style
    def _style_change(self, text: str, attr: str, value, merge: int, relayout: bool = False) -> None:
        if getattr(self.project.style, attr) == value:
            return
        self.change(text, lambda: setattr(self.project.style, attr, value), merge, relayout=relayout)

    def _on_deco(self) -> None:
        self._style_change("Deko", "deco", self.deco_combo.currentData(), -1)
        self.canvas.rebuild()  # the cells' bounding boxes grow for tape that sticks out
        if self.project.style.deco != "none" and self.project.layout_kind == "shape":
            self.statusBar().showMessage("Deko gibt es nicht bei Formen (Herz, Text …).", 6000)

    def _bg_change(self, text: str, attr: str, value, merge: int = -1) -> None:
        if getattr(self.project.style.background, attr) == value:
            return
        self.change(text, lambda: setattr(self.project.style.background, attr, value), merge)

    def _pick_color(self, button: QPushButton, title: str, target: str) -> None:
        c = QColorDialog.getColor(QColor(button.property("color")), self, title)
        if not c.isValid():
            return
        value = c.name()
        set_button_color(button, value)
        if target.startswith("bg."):
            self._bg_change(title, target[3:], value)
        else:
            self._style_change(title, target, value, -1)

    def _on_bg_kind(self, _i: int) -> None:
        kind = self.bg_kind.currentData()
        if kind == "image" and not self.project.style.background.image:
            self._choose_bg_image()
            if not self.project.style.background.image:
                self.bg_kind.setCurrentIndex(self.bg_kind.findData(self.project.style.background.kind))
                return
        self._bg_change("Hintergrund", "kind", kind)
        self._update_bg_widgets()

    def _choose_bg_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "Hintergrundbild wählen", self._last_dir(), "Bilder (*.jpg *.jpeg *.png *.webp *.tif *.tiff *.heic *.heif)"
        )
        if path:
            def fn():
                self.project.style.background.image = path
                self.project.style.background.kind = "image"

            self.change("Hintergrundbild", fn)
            self._sync_controls()

    # ================================================================ style templates
    def _fill_styles(self, select: str | None = None) -> None:
        self.style_combo.blockSignals(True)
        self.style_combo.clear()
        self.style_combo.addItem("— Vorlage wählen —", None)
        own = False
        for name, _style, builtin in self.styles.list():
            if not builtin and not own:
                self.style_combo.insertSeparator(self.style_combo.count())
                own = True
            self.style_combo.addItem(name if builtin else f"{name} (eigene)", name)
        self.style_combo.setCurrentIndex(max(0, self.style_combo.findData(select)) if select else 0)
        self.style_combo.blockSignals(False)
        self._update_style_buttons()

    def _update_style_buttons(self) -> None:
        name = self.style_combo.currentData()
        builtin = {n for n, _s, b in self.styles.list() if b}
        self.style_del_btn.setEnabled(bool(name) and name not in builtin)

    def apply_style_template(self, name: str | None) -> None:
        """Apply a style template (in a calendar: to all pages)."""
        self._update_style_buttons()
        if not name:
            return
        template = self.styles.get(name)
        if template is None:
            return
        new = apply_template(self.project.style, template)
        relayout = (new.gap_mm, new.margin_mm, new.border_mm) != (
            self.project.style.gap_mm, self.project.style.margin_mm, self.project.style.border_mm)

        def fn():
            self.project.style = new

        self.change(f"Stilvorlage „{name}“", fn, relayout=relayout)
        self._sync_controls()
        self.canvas.rebuild()
        where = " auf allen Kalenderseiten" if self.calendar is not None else ""
        self.statusBar().showMessage(f"Stilvorlage „{name}“{where} angewendet (Rückgängig mit Strg+Z).", 8000)

    def save_style_template(self) -> None:
        name, ok = QInputDialog.getText(self, "Stilvorlage speichern",
                                        "Name der Vorlage (Abstände, Rahmen, Schatten, Deko, Hintergrund, Filter):")
        name = name.strip()
        if not ok or not name:
            return
        existing = {n for n, _s, b in self.styles.list() if not b}
        if name in existing and QMessageBox.question(
                self, "Stilvorlage speichern", f"Die Vorlage „{name}“ gibt es schon. Überschreiben?"
        ) != QMessageBox.StandardButton.Yes:
            return
        try:
            self.styles.save(name, self.project.style)
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, "Stilvorlage speichern", str(e))
            return
        self._fill_styles(select=name)
        self.statusBar().showMessage(f"Stilvorlage „{name}“ gespeichert.", 6000)

    def delete_style_template(self) -> None:
        name = self.style_combo.currentData()
        if not name:
            return
        if QMessageBox.question(self, "Stilvorlage löschen", f"Die Vorlage „{name}“ löschen?") \
                != QMessageBox.StandardButton.Yes:
            return
        self.styles.delete(name)
        self._fill_styles()

    # ================================================================ colours from the photos
    def color_suggestions(self) -> dict[str, list[str]]:
        """Colour proposals from the photos of the collage (or the pool) and the season."""
        prj = self.project
        paths = [c.path for c in prj.cells] or list(prj.photos)
        arrays = []
        for p in paths[:40]:
            img = self.proxies.get(p)
            if img is None:
                self.proxies.request(p)
                continue
            small = img.scaled(64, 64, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)
            arrays.append((qimage_to_array(small) * 255).astype("uint8"))
        out = suggestions(dominant_colors(arrays))
        if self.calendar is not None:
            out["season"] = list(SEASON[self.calendar.current])
        return out

    def apply_colors(self, kind: str, colors: list[str]) -> None:
        """``kind``: background (one colour), gradient (two), frame (one)."""
        style = self.project.style

        def fn():
            bg = style.background
            if kind == "background":
                bg.kind, bg.color = "color", colors[0]
            elif kind == "gradient":
                bg.kind, bg.color, bg.color2 = "gradient", colors[0], colors[1]
            elif kind == "frame":
                style.border_color = colors[0]
                if style.border_mm <= 0:
                    style.border_mm = 1.5

        self.change({"background": "Hintergrundfarbe", "gradient": "Verlauf", "frame": "Rahmenfarbe"}[kind], fn,
                    relayout=kind == "frame")
        self._sync_controls()

    def show_palette_menu(self) -> None:
        sug = self.color_suggestions()
        menu = QMenu(self)

        def swatch(colors: list[str]) -> QIcon:
            pix = QPixmap(40, 20)
            pix.fill(QColor(colors[0]))
            if len(colors) > 1:
                p = QPainter(pix)
                g = QLinearGradient(0, 0, 0, 20)
                g.setColorAt(0, QColor(colors[0]))
                g.setColorAt(1, QColor(colors[1]))
                p.fillRect(pix.rect(), g)
                p.end()
            return QIcon(pix)

        if not sug["background"]:
            a = menu.addAction("Noch keine Fotos (oder Vorschauen laden noch)")
            a.setEnabled(False)
        else:
            menu.addSection("Hintergrund passend zu den Fotos")
            for c in sug["background"]:
                menu.addAction(swatch([c]), c).triggered.connect(lambda _=False, c=c: self.apply_colors("background", [c]))
            menu.addAction(swatch(sug["gradient"]), "Verlauf in der Akzentfarbe").triggered.connect(
                lambda: self.apply_colors("gradient", sug["gradient"]))
            menu.addSection("Rahmenfarbe")
            for c in sug["frame"]:
                menu.addAction(swatch([c]), c).triggered.connect(lambda _=False, c=c: self.apply_colors("frame", [c]))
        if "season" in sug:
            light, mid, accent = sug["season"]
            menu.addSection(f"Jahreszeit ({PAGE_NAMES[self.calendar.current]})")
            menu.addAction(swatch([light]), "Hintergrund hell").triggered.connect(
                lambda: self.apply_colors("background", [light]))
            menu.addAction(swatch([light, mid]), "Verlauf").triggered.connect(
                lambda: self.apply_colors("gradient", [light, mid]))
            menu.addAction(swatch([accent]), "Rahmen in der Monatsfarbe").triggered.connect(
                lambda: self.apply_colors("frame", [accent]))
        menu.exec(self.palette_btn.mapToGlobal(self.palette_btn.rect().bottomLeft()))

    def _bg_from_selected(self) -> None:
        idx = self.canvas.selected
        if idx < 0:
            QMessageBox.information(self, "Unschärfe-Hintergrund", "Bitte zuerst ein Feld in der Collage anklicken.")
            return

        def fn():
            self.project.style.background.kind = "blur"
            self.project.style.background.blur_photo = idx

        self.change("Unschärfe-Hintergrund", fn)
        self._sync_controls()

    def _threshold_change(self, which: str, value: int) -> None:
        th = self.project.thresholds
        if getattr(th, which) == value:
            return
        self.change("Ampel-Schwelle", lambda: setattr(th, which, float(value)), MERGE_TH)

    # ================================================================ profiles
    def _fill_profiles(self) -> None:
        self.profile_combo.blockSignals(True)
        self.profile_combo.clear()
        names = [p.name for p in self.store.list()]
        if self.project.profile.name not in names:
            names.append(self.project.profile.name)  # profile embedded in a project
        self.profile_combo.addItems(names)
        self.profile_combo.setCurrentText(self.project.profile.name)
        self.profile_combo.blockSignals(False)

    def _on_profile_chosen(self, _i: int) -> None:
        name = self.profile_combo.currentText()
        p = self.store.get(name)
        if p is None or p.name == self.project.profile.name and p == self.project.profile:
            return
        self.settings.setValue("profile", p.name)
        self.change("Format", lambda: setattr(self.project, "profile", p), relayout=True)
        self.canvas.rebuild()

    def manage_profiles(self) -> None:
        dlg = ProfileDialog(self.store, self.project.profile.name, self)
        if dlg.exec():
            name = dlg.selected_name()
            p = self.store.get(name) if name else None
            if p is not None:
                self.settings.setValue("profile", p.name)
                self.change("Format", lambda: setattr(self.project, "profile", p), relayout=True)
                self.canvas.rebuild()
        self._fill_profiles()

    # ================================================================ photos
    def _import(self, paths: list[Path], as_folder: Path | None = None, use: bool = False, replace: bool = False) -> None:
        """Read photos into the pool. With ``use`` they also go into the collage;
        with ``replace`` the photos the pool had before are dropped."""
        files = expand_paths(paths, recursive=as_folder is None)
        if as_folder is not None:
            files = scan_folder(as_folder)
        if not files:
            self.statusBar().showMessage("Keine unterstützten Bilder gefunden.", 6000)
            return
        self.setCursor(Qt.CursorShape.WaitCursor)
        try:
            infos, failed = read_infos([f for f in files if f not in self.infos])
        finally:
            self.unsetCursor()
        self.infos.update(infos)
        good = [f for f in files if f in self.infos]

        had_cells = bool(self.project.cells)

        def fn():
            if replace:
                self.project.remove_photos(list(self.project.photos))
                self.project.watch_folder, self.project.more_folders = None, []
            if as_folder is not None:
                self.project.add_folder(as_folder)
            self.project.add_photos(good, self.infos, self._scores(), use=use)
            if use:
                self.project.excluded.difference_update(good)

        self.change("Fotos hinzufügen", fn, relayout=use or (replace and had_cells))
        for p in good:
            self.proxies.request(p)
        self.analyze(good)
        self._watch_current()
        self._refresh_pool()
        if use:
            msg = f"{len(good)} Fotos in die Collage übernommen."
        else:
            msg = f"{len(good)} Fotos im Fotopool – zum Verwenden auf die Collage ziehen."
        if failed:
            msg += f" {len(failed)} Dateien konnten nicht gelesen werden: " + ", ".join(p.name for p in failed[:5])
        self.statusBar().showMessage(msg, 8000)

    def open_folder(self, folder: Path) -> None:
        if self.calendar is not None:
            scope = self._ask_folder_scope(folder)
            if scope == "all":
                self.share_folder(folder)
            elif scope == "page":
                self.assign_folder(folder)
            return
        if self.project.photos:
            choice = self._ask_add_or_replace(folder, "die Collage")
            if choice == "add":
                self.add_folder(folder)
                return
            if choice != "replace" or not self._maybe_save():
                return
        self._new_project_state()
        self.settings.setValue("lastDir", str(folder))
        self._import([folder], as_folder=folder)
        self.undo.clear()

    def add_folder(self, folder: Path) -> None:
        """Put the photos of another folder into the pool; the collage stays as it is."""
        if folder in self.project.folders():
            self._bring_back(folder)
            return
        self.settings.setValue("lastDir", str(folder))
        self._import([folder], as_folder=folder)

    def _bring_back(self, folder: Path) -> None:
        """The folder is already in the pool: bring back its photos that were taken
        out of the pool (e.g. with "Unbenutzte Fotos entfernen"), unused."""
        known = set(self.project.photos)
        back = [p for p in scan_folder(folder) if p not in known and p not in self._ignored_files]
        if not back:
            self.statusBar().showMessage(f"Alle Fotos aus „{folder.name}“ sind schon im Fotopool.", 6000)
            return
        got = self._read_infos_shown([p for p in back if p not in self.infos], f"„{folder.name}“")
        if got is None:
            return
        self.infos.update(got[0])
        back = [p for p in back if p in self.infos]

        def fn():
            self.project.add_photos(back, self.infos, self._scores(), use=False)

        self.change("Fotos zurückholen", fn)
        for p in back:
            self.proxies.request(p)
        self.analyze(back)
        self._refresh_pool()
        self.statusBar().showMessage(
            f"{len(back)} Foto{'s' if len(back) != 1 else ''} aus „{folder.name}“ wieder im Fotopool "
            "(noch nicht in der Collage).", 10000)

    def add_folder_dialog(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Weiteren Ordner hinzufügen", self._last_dir())
        if not folder:
            return
        folder = Path(folder)
        if self.calendar is not None:
            scope = self._ask_folder_scope(folder)
            if scope == "all":
                self.share_folder(folder)
            elif scope == "page":
                self.add_folder(folder)
        else:
            self.add_folder(folder)

    def assign_folder(self, folder: Path) -> None:
        """Calendar: a folder for the current page (its photos go into the pool)."""
        name = PAGE_NAMES[self.calendar.current]
        if self.project.photos:
            choice = self._ask_add_or_replace(folder, f"die Seite „{name}“")
            if choice == "add":
                self.add_folder(folder)
            elif choice == "replace":
                self.settings.setValue("lastDir", str(folder))
                self._import([folder], as_folder=folder, replace=True)
            return
        self.settings.setValue("lastDir", str(folder))
        self._import([folder], as_folder=folder)

    def _ask_add_or_replace(self, folder: Path, what: str) -> str | None:
        """The pool already has photos: add the folder (``"add"``) or start anew (``"replace"``)?"""
        prj = self.project
        used = len(prj.cells)
        box = QMessageBox(self)
        box.setWindowTitle("Ordner öffnen")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(f"Fotos aus „{folder.name}“ zusätzlich verwenden?")
        box.setInformativeText(
            f"Im Fotopool sind schon {len(prj.photos)} Fotos, {used} davon in der Collage.\n\n"
            f"Hinzufügen: Die neuen Fotos kommen in den Fotopool, {what} bleibt wie sie ist – "
            "so kannst du Fotos aus mehreren Ordnern mischen.\n"
            "Neu beginnen: nur noch die Fotos aus dem neuen Ordner, die Collage startet leer."
        )
        add = box.addButton("Hinzufügen", QMessageBox.ButtonRole.AcceptRole)
        new = box.addButton("Neu beginnen", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Abbrechen", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(add)
        box.exec()
        if box.clickedButton() is add:
            return "add"
        if box.clickedButton() is new:
            return "replace"
        return None

    def _ask_folder_scope(self, folder: Path) -> str | None:
        """Calendar: should a folder serve all pages (``"all"``) or only this one (``"page"``)?"""
        name = PAGE_NAMES[self.calendar.current]
        box = QMessageBox(self)
        box.setWindowTitle("Ordner öffnen")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(f"Wofür sollen die Fotos aus „{folder.name}“ zur Auswahl stehen?")
        box.setInformativeText(
            "Für alle Seiten: Die Fotos erscheinen im Fotopool jeder Kalenderseite, "
            "du ziehst pro Monat die passenden in die Collage.\n"
            f"Nur für {name}: Der Ordner gehört allein zu dieser Seite."
        )
        all_btn = box.addButton("Für alle Seiten", QMessageBox.ButtonRole.AcceptRole)
        one_btn = box.addButton(f"Nur für {name}", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Abbrechen", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(all_btn)
        box.exec()
        if box.clickedButton() is all_btn:
            return "all"
        if box.clickedButton() is one_btn:
            return "page"
        return None

    def share_folder(self, folder: Path) -> None:
        """Calendar: offer the photos of ``folder`` in the pool of every page."""
        cal = self.calendar
        files = scan_folder(folder)
        if not files:
            self.statusBar().showMessage("Keine unterstützten Bilder gefunden.", 6000)
            return
        self.settings.setValue("lastDir", str(folder))
        self.setCursor(Qt.CursorShape.WaitCursor)
        try:
            infos, failed = read_infos([f for f in files if f not in self.infos])
        finally:
            self.unsetCursor()
        self.infos.update(infos)
        good = [f for f in files if f in self.infos]
        def fn():  # in addition to earlier shared folders; nothing on the pages changes
            if folder not in cal.shared_folders:
                cal.shared_folders.append(folder)
            for page in cal.pages:  # added again on purpose: also the photos taken out before
                page.dismissed -= set(good)
            cal.add_shared(good, self.infos)
            self.project.resort(self.infos, self._scores())

        self.change("Ordner für alle Seiten", fn)
        for p in good:
            self.proxies.request(p)
        self.analyze(good)
        self._watch_current()
        self._refresh_pool()
        msg = (f"{len(good)} Fotos stehen jetzt auf allen Kalenderseiten im Fotopool – "
               "pro Seite die passenden auf die Collage ziehen.")
        if failed:
            msg += f" {len(failed)} Dateien konnten nicht gelesen werden."
        self.statusBar().showMessage(msg, 10000)

    def open_folder_dialog(self) -> None:
        title = "Ordner mit Fotos öffnen"
        folder = QFileDialog.getExistingDirectory(self, title, self._last_dir())
        if folder:
            self.open_folder(Path(folder))

    def add_photos_dialog(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self, "Fotos hinzufügen", self._last_dir(), "Bilder (*.jpg *.jpeg *.png *.webp *.tif *.tiff *.heic *.heif)"
        )
        if files:
            self._import([Path(f) for f in files], use=False)

    # ================================================================ photo archive (NAS)
    def _archive_root(self) -> Path | None:
        """The archive of the opened folders, else the one used last."""
        from ..core.archive import find_root

        for folder in self.project.folders():
            root = find_root(folder)
            if root is not None:
                return root
        if self.calendar is not None:
            for folder in self.calendar.shared_folders:
                root = find_root(folder)
                if root is not None:
                    return root
        last = self.settings.value("archiveRoot", "")
        if last and Archive.is_archive(Path(last)):
            return Path(last)
        return None

    def _ask_archive_root(self) -> Path | None:
        from ..core.archive import find_root

        folder = QFileDialog.getExistingDirectory(
            self, "Fotoarchiv wählen (die Freigabe „Fotos“ auf dem NAS)", self._last_dir())
        if not folder:
            return None
        root = find_root(Path(folder))
        if root is None:
            QMessageBox.information(
                self, "Kein Fotoarchiv",
                f"In „{folder}“ (und darüber) wurde keine Analyse gefunden.\n\n"
                "Die Analyse läuft auf dem NAS (Docker-Container „collagen-archiv“) und legt ihre "
                "Ergebnisse im versteckten Ordner „.collagen“ der Freigabe ab. Bitte die Freigabe "
                "„Fotos“ selbst oder einen Ordner darin wählen. Anleitung: nas/ANLEITUNG.md.")
            return None
        return root

    def archive_browser(self) -> None:
        """Strg+B: the tab "Beste Fotos" in the left side bar (opening the archive
        the first time); pressed there, back to the pool."""
        panel = self._archive_panel
        if self.photo_tabs.currentWidget() is self.archive_tab and panel is not None:
            self.photo_tabs.setCurrentWidget(self.pool_tab)
            self.pool.setFocus()
            return
        root = self._archive_root()
        if root is None and panel is not None:
            root = panel.archive.root
        root = root or self._ask_archive_root()
        if root is None:
            return
        if panel is None or panel.archive.root != root:
            if not self._open_archive(root):
                return
        self._show_archive_tab()

    def _show_archive_tab(self) -> None:
        self.pool_dock.show()
        self.photo_tabs.setCurrentWidget(self.archive_tab)
        panel = self._archive_panel
        if panel is not None:
            (panel.tree if panel.tree_box.isVisible() else panel.grid).setFocus()

    def _on_photo_tab(self, _index: int) -> None:
        """The tab "Beste Fotos" opened by hand: open the archive known already."""
        if self.photo_tabs.currentWidget() is not self.archive_tab or self._archive_panel is not None:
            return
        root = self._archive_root()
        if root is not None:
            self._open_archive(root)

    def _open_archive(self, root: Path) -> bool:
        from .archiveui import ArchivePanel
        from ..core.archive import open_archive

        try:
            self.setCursor(Qt.CursorShape.WaitCursor)
            try:
                archive = open_archive(root, wait=False)  # a newer state follows in the background
            finally:
                self.unsetCursor()
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "Fotoarchiv", f"Das Fotoarchiv konnte nicht gelesen werden:\n{exc}")
            return False
        self.settings.setValue("archiveRoot", str(root))
        old = self._archive_panel
        if old is not None:
            old.shutdown()
            old.setParent(None)
            old.deleteLater()
        self.archive_hint.hide()
        thumb = int(self.settings.value("archiveThumb", 0) or 0)
        count = int(self.settings.value("archiveCount", 0) or 0)
        panel = ArchivePanel(archive, self.archive_tab, **({"thumb": thumb} if thumb else {}),
                             **({"count": count} if count else {}))
        panel.count.valueChanged.connect(lambda v: self.settings.setValue("archiveCount", v))
        panel.addRequested.connect(self._add_from_archive)
        panel.openFolderRequested.connect(self._on_files_dropped_folder)
        panel.thumbSizeChanged.connect(lambda v: self.settings.setValue("archiveThumb", v))
        self.archive_tab.layout().addWidget(panel)
        panel.show()
        self._archive_panel = panel
        self._update_archive_marks()
        if self.pool_dock.width() < 340:  # two columns of previews
            self.resizeDocks([self.pool_dock], [360], Qt.Orientation.Horizontal)
        return True

    def _update_archive_marks(self) -> None:
        """Tell the tab "Beste Fotos" which photos are in a collage already."""
        panel = self._archive_panel
        if panel is None:
            return
        cal = self.calendar
        marks: dict[Path, str] = {}
        if cal is not None:
            for path, pages in cal.used_on().items():
                marks[path] = ", ".join(SHORT_NAMES[i] for i in sorted(set(pages)))
        for path in self.project.active_photos():
            marks.setdefault(path, "")
        panel.set_used(marks)

    def _add_from_archive(self, paths: list[Path]) -> None:
        missing = [p for p in paths if not p.exists()]
        paths = [p for p in paths if p.exists()]
        if missing:
            self.statusBar().showMessage(
                f"{len(missing)} Fotos gibt es nicht mehr (verschoben?) – die nächste Analyse auf dem NAS "
                "bringt das in Ordnung.", 8000)
        if paths:
            self._import(paths, use=False)
            if self.photo_tabs.currentWidget() is not self.pool_tab:
                self.statusBar().showMessage(
                    f"{len(paths)} {'Foto' if len(paths) == 1 else 'Fotos'} in den Fotopool gelegt "
                    "(Strg+B zeigt den Fotopool)", 5000)

    def _on_files_dropped_folder(self, folder: Path) -> None:
        """"Ganzen Ordner öffnen" in the archive window: like dropping the folder."""
        self._on_files_dropped([Path(folder)], -1)

    def _on_files_dropped(self, paths: list[Path], cell: int, replace: bool = False) -> None:
        """Files from the file manager. A folder dropped into an empty project is
        opened (pool only); files dropped onto the collage are used in it."""
        if len(paths) == 1 and paths[0].is_dir():
            if not self.project.photos:
                self.open_folder(paths[0])
            elif self.calendar is not None:
                scope = self._ask_folder_scope(paths[0])
                if scope == "all":
                    self.share_folder(paths[0])
                elif scope == "page":
                    self.add_folder(paths[0])
            else:  # a further folder: into the pool, the collage stays
                self.add_folder(paths[0])
            return
        if replace and cell >= 0 and len(paths) == 1 and paths[0].is_file():
            path = paths[0]
            if path not in self.infos:
                infos, failed = read_infos([path])
                if failed:
                    self.statusBar().showMessage(f"Kann {path.name} nicht lesen.", 6000)
                    return
                self.infos.update(infos)
            self.proxies.request(path)

            def fn():
                self.project.add_photos([path], self.infos, self._scores())
                self.project.place_photo(cell, path)

            self.change("Foto in Feld einsetzen", fn)
            self._refresh_pool()
            return
        self._import(paths, use=True)

    def add_to_collage(self, paths: list[Path], confirm: bool = True) -> None:
        paths = [p for p in paths if p in self.project.excluded and p in self.infos]
        if not paths:
            return
        total = len(self.project.active_photos()) + len(paths)
        if confirm and len(paths) > 1 and total > MANY_PHOTOS:
            prf = self.project.profile
            answer = confirm_many(self, total, prf.width_mm, prf.height_mm, self._suggested_count())
            if answer == "select":
                self.auto_select_dialog()
                return
            if answer != "all":
                return
        self.change("In die Collage", lambda: self.project.excluded.difference_update(paths), relayout=True)

    def _suggested_count(self) -> int:
        prf = self.project.profile
        return suggested_count(prf.width_mm, prf.height_mm)

    def auto_select_dialog(self) -> None:
        """Stage 2 of the pre-selection: choose N photos of the pool automatically."""
        prj = self.project
        paths = [p for p in prj.photos if p in self.infos]
        if not paths:
            self.statusBar().showMessage("Der Fotopool ist leer.", 5000)
            return
        prf = prj.profile
        rated = all(p in self.ratings for p in paths)
        dlg = AutoSelectDialog(len(paths), self._suggested_count(), prf.width_mm, prf.height_mm, rated, self)
        if not dlg.exec():
            return
        chosen = auto_select(
            paths, self.infos, self.ratings, dlg.count.value(),
            best_of_series=dlg.series.isChecked(), skip_flagged=dlg.flagged.isChecked(),
            spread=dlg.spread.isChecked(), keep=set(prj.focus),
        )
        self.apply_selection(chosen)

    def apply_selection(self, chosen: list[Path]) -> None:
        prj = self.project
        keep = set(chosen)

        def fn():
            prj.excluded = {p for p in prj.photos if p not in keep}
            prj.locked &= keep

        self.change("Automatische Auswahl", fn, relayout=True)
        self.statusBar().showMessage(
            f"{len(keep)} Fotos ausgewählt; die übrigen {len(prj.photos) - len(keep)} bleiben im Fotopool. "
            "Rechtsklick auf ein Foto: „Ersetzen durch ähnliches Foto“.", 10000
        )

    def remove_from_collage(self, paths: list[Path]) -> None:
        paths = [p for p in paths if p not in self.project.excluded]
        if paths:
            self.change("Aus der Collage nehmen", lambda: self.project.excluded.update(paths), relayout=True)

    def _remove_cell(self, index: int) -> None:
        if 0 <= index < len(self.project.cells):
            self.remove_from_collage([self.project.cells[index].path])

    def _toggle_used(self, paths: list[Path]) -> None:
        def fn():
            for p in paths:
                if p in self.project.excluded:
                    self.project.excluded.discard(p)
                else:
                    self.project.excluded.add(p)

        self.change("Foto verwenden / nicht verwenden", fn, relayout=True)

    def _toggle_focus(self, path: Path) -> None:
        def fn():
            if path in self.project.focus:
                self.project.focus.discard(path)
            else:
                self.project.focus.add(path)
                self.project.excluded.discard(path)

        self.change("Hauptbild", fn, relayout=True)

    def _set_pool_thumb(self, size: int) -> None:
        self.pool.set_thumb_size(size)
        self.settings.setValue("poolThumb", self.pool.thumb)
        if self.thumb_size.value() != self.pool.thumb:
            self.thumb_size.blockSignals(True)
            self.thumb_size.setValue(self.pool.thumb)
            self.thumb_size.blockSignals(False)

    def show_preview(self, path: Path | None = None, keys: list[Path] | None = None, parent=None,
                     actions=None) -> None:
        """Fotopool → Leertaste: the photo large, arrow keys browse the pool (or ``keys``)."""
        from .viewer import Action, PhotoViewer

        keys = self.pool.visible_paths() if keys is None else list(keys)
        own_actions = actions
        if path is None:
            current = self.pool.currentItem()
            path = current.data(Qt.ItemDataRole.UserRole + 1) if current is not None else None
        if path not in keys:
            return

        def load(p):
            img = self.proxies.get(p)
            if img is None:
                self.proxies.request(p)
            return img

        def describe(p):
            used = p in self.project.active_photos()
            lines = ["<b>in der Collage</b>" if used else "nicht in der Collage"]
            info = self.infos.get(p)
            if info is not None:
                if info.taken:
                    lines.append(f"{info.taken:%d.%m.%Y %H:%M}")
                lines.append(f"{info.width} × {info.height} px")
            q = self.ratings.get(p)
            if q is not None:
                lines.append(f"Qualität {q.score:.0f}/100")
                if q.group is not None:
                    lines.append(f"Serie {q.group}" + (" (bestes Foto)" if q.best_in_group else ""))
                lines += [h for h in q.hints if not h.startswith("Serie")]
            elsewhere = self.pool._elsewhere.get(p)
            if elsewhere:
                lines.append(f"auch auf: {elsewhere}")
            return p.name, f"<b>{html.escape(p.name)}</b> · " + " · ".join(lines)

        def actions(p):
            used = p in self.project.active_photos()
            out = [Action("Aus der Collage nehmen" if used else "In die Collage", "Return",
                          lambda: self._toggle_used([p]))]
            cell = self.canvas.selected
            if not used and 0 <= cell < len(self.project.cells):
                old = self.project.cells[cell].path
                out.append(Action(f"Statt „{old.name}“ einsetzen", "Ctrl+Return",
                                  lambda: self._on_photos_dropped([p], cell, True)))
            return out

        old = getattr(self, "_viewer", None)
        if old is not None:
            old.close()
        viewer = PhotoViewer(parent or self, keys, keys.index(path), load, describe, own_actions or actions)
        self.proxies.ready.connect(viewer.image_ready)

        def gone(_r=0) -> None:
            try:
                self.proxies.ready.disconnect(viewer.image_ready)
            except (RuntimeError, TypeError):
                pass

        viewer.finished.connect(gone)
        viewer.destroyed.connect(lambda: setattr(self, "_viewer", None))
        viewer.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._viewer = viewer
        viewer.show()

    def _remove_photos(self, paths: list[Path]) -> None:
        cal = self.calendar
        shared = [p for p in paths if cal is not None and p in cal.shared]

        def fn():
            if shared:  # gone from every page's pool (pages that use it keep it)
                cal.remove_shared(shared)
            self.project.remove_photos(paths)
            self.project.dismissed.update(paths)  # a watched folder must not bring them back

        self.change("Fotos entfernen", fn, relayout=True)
        self._refresh_pool()
        self._reassess()

    def remove_unused_dialog(self) -> None:
        """Bearbeiten → Unbenutzte Fotos aus dem Pool entfernen: keeps only the
        photos that are in the collage (in a calendar: on this page or all pages)."""
        cal = self.calendar
        here = len(self.project.unused_photos())
        pages: list[int] | None = None
        note = ("Die Fotos selbst bleiben, wo sie sind – nur der Fotopool wird kleiner, und das Projekt "
                "öffnet schneller. Ein beobachteter Ordner holt sie nicht zurück, neu hinzukommende Fotos "
                "erscheinen aber weiterhin. Zurück holt sie Strg+Z – oder später den Ordner noch einmal öffnen.")
        if cal is None:
            if not here:
                self.statusBar().showMessage("Alle Fotos im Fotopool sind in der Collage.", 6000)
                return
            if QMessageBox.question(
                self, "Unbenutzte Fotos entfernen",
                f"{here} Foto{'s' if here != 1 else ''}, die nicht in der Collage {'sind' if here != 1 else 'ist'}, "
                f"aus dem Fotopool entfernen?\n\n{note}",
            ) != QMessageBox.StandardButton.Yes:
                return
        else:
            unused = cal.unused_photos()
            total = sum(len(u) for u in unused.values())
            if not total:
                self.statusBar().showMessage("Auf keiner Seite liegen unbenutzte Fotos im Fotopool.", 6000)
                return
            box = QMessageBox(self)
            box.setWindowTitle("Unbenutzte Fotos entfernen")
            box.setIcon(QMessageBox.Icon.Question)
            box.setText(f"Fotos, die auf keinem Kalenderblatt verwendet werden, aus dem Fotopool entfernen?\n\n"
                        f"Diese Seite: {here} · alle Seiten zusammen: {total}\n\n{note}")
            b_here = box.addButton(f"Nur diese Seite ({here})", QMessageBox.ButtonRole.AcceptRole) if here else None
            b_all = box.addButton(f"Alle Seiten ({total})", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("Abbrechen", QMessageBox.ButtonRole.RejectRole)
            box.setDefaultButton(b_here or b_all)
            box.exec()
            if box.clickedButton() == b_here:
                pages = [cal.current]
            elif box.clickedButton() != b_all:
                return
        count = 0

        def fn():
            nonlocal count
            count = cal.remove_unused(pages) if cal is not None else len(self.project.remove_unused())

        self.change("Unbenutzte Fotos entfernen", fn)
        self._refresh_pool()
        self._reassess()
        self.statusBar().showMessage(
            f"{count} unbenutzte Foto{'s' if count != 1 else ''} aus dem Fotopool entfernt (Strg+Z holt sie zurück).",
            10000)

    # ================================================================ quality analysis
    def analyze(self, paths: list[Path]) -> None:
        """Measure new photos in the background, then re-rate the whole pool."""
        todo = [p for p in paths if p not in self.metrics]
        self._analysis_queue.update(todo)
        if self._analysis_running:
            return
        if not self._analysis_queue:
            self._reassess()
            return
        batch = sorted(self._analysis_queue)
        self._analysis_queue.clear()
        self._analysis_running = True

        def done(result):
            self._analysis_running = False
            self.metrics.update(result)
            if self._analysis_queue:
                self.analyze([])
            else:
                self._reassess()

        def failed(msg):
            self._analysis_running = False
            self.statusBar().showMessage(f"Analyse fehlgeschlagen: {msg}", 8000)

        run_async(
            measure_many,
            batch,
            self.analysis_cache,
            on_done=done,
            on_error=failed,
            on_progress=lambda d, t: self.pool_label.setText(f"Analysiere Fotos … {d}/{t}"),
        )

    def _reassess(self) -> None:
        paths = [p for p in self.project.photos if p in self.metrics and p in self.infos]
        qs = assess([self.infos[p] for p in paths], [self.metrics[p] for p in paths])
        self.ratings = dict(zip(paths, qs))
        faces = {p: m.faces for p, m in self.metrics.items() if m.faces}
        if faces != self.canvas.faces:
            self.canvas.faces = faces
            self.page_bar.faces = faces
            self.canvas.refresh()
            self._thumb_timer.start()
            if self.calendar is not None:
                self.page_bar.refresh_icons()
        if self.project.order == "quality":
            self.project.resort(self.infos, self._scores())
            self._refresh_pool()
        self.pool.set_quality(self.ratings)
        self._update_pool_label()

    def _refresh_pool(self) -> None:
        prj = self.project
        self.pool.set_photos(prj.photos, set(prj.active_photos()), prj.focus)
        self._update_elsewhere()

    def _update_elsewhere(self) -> None:
        """Calendar: tell the pool which photos already appear on other pages."""
        cal = self.calendar
        if cal is None:
            self.pool.set_elsewhere({})
            self._update_archive_marks()
            return
        marks = {}
        for path, pages in cal.used_on().items():
            other = [SHORT_NAMES[i] for i in sorted(set(pages)) if i != cal.current]
            if other:
                marks[path] = ", ".join(other)
        self.pool.set_elsewhere(marks)
        self._update_archive_marks()

    def _scores(self) -> dict:
        return {p: q.score for p, q in self.ratings.items()}

    def use_best_of_series(self) -> None:
        drop = [p for p, q in self.ratings.items() if q.group is not None and not q.best_in_group and p not in self.project.excluded]
        if not drop:
            self.statusBar().showMessage("Keine Serien oder Dubletten in der Collage.", 5000)
            return
        self.change("Serien: nur bestes Foto", lambda: self.project.excluded.update(drop), relayout=True)
        self.statusBar().showMessage(f"{len(drop)} ähnliche Fotos aus der Collage genommen (bleiben im Fotopool).", 8000)

    def drop_flagged(self) -> None:
        drop = [p for p, q in self.ratings.items() if (q.blurry or q.dark or q.bright) and p not in self.project.excluded]
        if not drop:
            self.statusBar().showMessage("Keine unscharfen oder fehlbelichteten Fotos in der Collage.", 5000)
            return
        self.change("Auffällige Fotos nicht verwenden", lambda: self.project.excluded.update(drop), relayout=True)
        self.statusBar().showMessage(f"{len(drop)} Fotos aus der Collage genommen (bleiben im Fotopool).", 8000)

    def _update_pool_label(self) -> None:
        prj = self.project
        n_all, n_used = len(prj.photos), len(prj.active_photos())
        text = f"<b>{n_all}</b> Fotos, davon <b>{n_used}</b> in der Collage"
        flagged = sum(1 for p, q in self.ratings.items() if p in set(prj.photos) and (q.blurry or q.dark or q.bright))
        groups = {q.group for q in self.ratings.values() if q.group is not None}
        if flagged or groups:
            parts = []
            if flagged:
                parts.append(f"{flagged} auffällig")
            if groups:
                parts.append(f"{len(groups)} Serie{'n' if len(groups) != 1 else ''}")
            text += f"<br><span style='color:{warn_color()}'>{' · '.join(parts)}</span>"
        self.pool_label.setText(text)

    # ================================================================ canvas interaction
    def _on_crop(self, index: int, crop: Crop, final: bool, before: Crop | None, merge: bool) -> None:
        if index >= len(self.project.cells):
            return
        path = self.project.cells[index].path
        if not final:
            self.project.crops[path] = crop
            self.canvas.refresh()
            return
        prev = before if before is not None else self.project.crops.get(path, Crop())
        self.project.crops[path] = prev  # snapshot "before" with the old crop

        def fn():
            if crop == Crop():
                self.project.crops.pop(path, None)
            else:
                self.project.crops[path] = crop

        self.change("Ausschnitt", fn, MERGE_CROP * 1000 + index if merge else -1)

    def _on_swap(self, a: int, b: int) -> None:
        self.change("Fotos tauschen", lambda: self.project.swap_cells(a, b))

    def _on_move(self, src: int, dst: int, after: bool) -> None:
        """A cell dropped next to another one of its row (column): it moves there with its size."""
        if self.project.move_plan(src, dst, after) is not None:
            self.change("Foto verschieben", lambda: self.project.move_cell(src, dst, after))

    def _on_photos_dropped(self, paths: list[Path], cell: int, replace: bool) -> None:
        """Photos dragged from the pool onto the collage."""
        paths = [p for p in paths if p in self.infos]
        if not paths:
            return
        if replace and cell >= 0:
            self.change("Foto ersetzen", lambda: self.project.place_photo(cell, paths[0]))
        else:
            self.add_to_collage(paths)

    def _cell_menu(self, index: int, pos) -> None:
        menu = QMenu(self)
        a_swap = menu.addAction("Mit anderem Feld tauschen … (dann Ziel anklicken)")
        a_front = menu.addAction("Ganz nach vorne")
        a_back = menu.addAction("Ganz nach hinten")
        a_reset = menu.addAction("Ausschnitt zurücksetzen")
        a_trim = menu.addAction("Zuschneiden …")
        trimmed = 0 <= index < len(self.project.cells) and self.project.cells[index].path in self.project.trims
        a_untrim = menu.addAction("Zuschnitt aufheben (ganzes Foto)") if trimmed else None
        a_adjust = menu.addAction("Foto korrigieren …")
        a_focus = menu.addAction("Als Hauptbild markieren (an/aus)")
        a_blur = menu.addAction("Als Unschärfe-Hintergrund verwenden")
        a_caption = menu.addAction("Beschriftung …") if self.project.frame == "polaroid" else None
        locked = 0 <= index < len(self.project.cells) and self.project.cells[index].path in self.project.locked
        a_lock = menu.addAction("Sperre aufheben" if locked else "Feld sperren (Platz behalten)")
        menu.addSeparator()
        similar = []
        if 0 <= index < len(self.project.cells):
            path = self.project.cells[index].path
            pool = [p for p in self.project.photos if p in self.project.excluded and p in self.infos]
            similar = similar_photos(path, pool, self.infos, self.ratings)
        a_similar = menu.addAction(f"Ersetzen durch ähnliches Foto … ({len(similar)})" if similar else
                                   "Ersetzen durch ähnliches Foto (keins im Fotopool)")
        a_similar.setEnabled(bool(similar))
        menu.addSeparator()
        a_remove = menu.addAction("Aus der Collage nehmen")
        chosen = menu.exec(pos)
        if chosen is None:
            return
        if chosen == a_similar:
            self.choose_similar(index, similar)
        elif chosen == a_trim:
            self.trim_photo(index)
        elif a_untrim is not None and chosen == a_untrim:
            path = self.project.cells[index].path
            self.change("Zuschnitt aufheben", lambda: self.project.set_trim(path, None), relayout=True)
        elif chosen == a_adjust:
            self.adjust_photo(index)
        elif chosen == a_front:
            self.restack(index, True)
        elif chosen == a_back:
            self.restack(index, False)
        elif chosen == a_swap:
            self.canvas.set_swap_source(index)
        elif chosen == a_reset:
            self.reset_crop()
        elif chosen == a_focus:
            self.toggle_focus_selected()
        elif chosen == a_blur:
            self._bg_from_selected()
        elif a_caption is not None and chosen == a_caption:
            self.edit_caption(index)
        elif chosen == a_lock:
            self.toggle_lock(index)
        elif chosen == a_remove:
            self.remove_selected_cell()

    def _on_adjust(self, adj: Adjust) -> None:
        """Panel "Bildkorrektur": repeated moves of the same slider become one undo step."""
        cur = self.project.style.adjust
        names = ["brightness", "contrast", "saturation", "warmth", "amount"]
        diff = [n for n in names if getattr(adj, n) != getattr(cur, n)]
        same_rest = all(getattr(adj, n) == getattr(cur, n) for n in ("auto", "filter"))
        merge = MERGE_ADJUST + names.index(diff[0]) if len(diff) == 1 and same_rest else -1
        self._style_change("Bildkorrektur", "adjust", adj, merge)

    def adjust_photo(self, index: int) -> None:
        """Corrections and filter for one photo (in addition to the ones for all photos)."""
        prj = self.project
        if not 0 <= index < len(prj.cells):
            return
        path = prj.cells[index].path
        own = prj.adjusts.get(path, Adjust())
        dlg = PhotoAdjustDialog(self.proxies.get(path), path.name, own, prj.style.adjust, self)
        if not dlg.exec():
            return
        new = dlg.own()
        if new == own:
            return

        def fn():
            if new.neutral:
                prj.adjusts.pop(path, None)
            else:
                prj.adjusts[path] = new

        self.change("Foto korrigieren", fn)

    def adjust_selected(self) -> None:
        if 0 <= self.canvas.selected < len(self.project.cells):
            self.adjust_photo(self.canvas.selected)

    def trim_selected(self) -> None:
        if 0 <= self.canvas.selected < len(self.project.cells):
            self.trim_photo(self.canvas.selected)
        else:
            self.statusBar().showMessage("Erst ein Foto in der Collage anklicken, dann Z (Zuschneiden).", 5000)

    def trim_photo(self, index: int) -> None:
        """Zuschneiden: cut a section out of a photo. Keeping the cell's shape, the
        photo fits its cell again; a free section rearranges the collage."""
        from .adjusted import adjusted
        from .trimdialog import TrimDialog
        from ..core.layout import photo_area
        from ..core.render import crop_box

        prj = self.project
        if not 0 <= index < len(prj.cells):
            return
        cell = prj.cells[index]
        path = cell.path
        raw = self.infos.get(path)
        img = self.proxies.get(path)
        if raw is None or img is None:
            self.proxies.request(path)
            self.statusBar().showMessage(f"{path.name} lädt noch – gleich noch einmal versuchen.", 5000)
            return
        aspect = photo_area(cell.rect, prj.style.border_mm, prj.frame).aspect
        info = prj.trimmed(raw)
        box = crop_box(info.width, info.height, aspect, prj.crop_for(path, aspect, raw, self.canvas.faces.get(path)))
        x0, y0, x1, y1 = info.source_box(box, raw.width, raw.height)  # what the cell shows, in the whole photo
        keep = str(self.settings.value("trimKeepAspect", "true")).lower() != "false"
        dlg = TrimDialog(adjusted(img, prj.adjust_for(path)) or img, (raw.width, raw.height),
                         (x0 / raw.width, y0 / raw.height, x1 / raw.width, y1 / raw.height), aspect,
                         path.name, keep, self)
        if not dlg.exec():
            return
        self.settings.setValue("trimKeepAspect", "true" if dlg.keep.isChecked() else "false")
        trim = dlg.trim()
        if trim == prj.trims.get(path) and path not in prj.crops:
            return
        new = raw.trimmed(trim)
        relayout = abs(new.aspect / aspect - 1) > 0.02  # another shape: arrange the collage anew
        self.change("Zuschneiden", lambda: prj.set_trim(path, trim), relayout=relayout)
        if relayout:
            self.statusBar().showMessage("Zugeschnitten – die Collage wird neu angeordnet (Strg+Z: zurück).", 6000)

    def choose_similar(self, index: int, similar: list[Path]) -> None:
        """"Ersetzen durch ähnliches Foto": the candidates large, for comparing."""
        from .similardialog import SimilarDialog
        from .viewer import Action

        if not similar or not 0 <= index < len(self.project.cells):
            return
        current = self.project.cells[index].path
        dlg: SimilarDialog | None = None

        def preview(keys, path):
            def actions(p):
                return [Action("Dieses Foto einsetzen", "Return", lambda: (setattr(dlg, "chosen", p), dlg.accept()))]
            self.show_preview(path, keys=keys, parent=dlg, actions=actions)

        size = int(self.settings.value("similarThumb", 0) or 0) or 220
        dlg = SimilarDialog(current, similar, self.proxies, self._photo_label, self, size=size, preview=preview)
        ok = dlg.exec()
        self.settings.setValue("similarThumb", dlg.thumb)
        viewer = getattr(self, "_viewer", None)
        if viewer is not None:
            viewer.close()
        if ok and dlg.chosen is not None:
            self.replace_cell(index, dlg.chosen)

    def proof_dialog(self) -> None:
        """Test print: a region around the selected photo at 100 % on A4 (PDF)."""
        prj = self.project
        if not prj.cells:
            self.statusBar().showMessage("Die Collage ist noch leer.", 5000)
            return
        sel = self.canvas.selected
        if 0 <= sel < len(prj.cells):
            r = prj.cells[sel].rect
            center = (r.x + r.w / 2, r.y + r.h / 2)
        else:
            center = (prj.profile.width_mm / 2, prj.profile.height_mm / 2)
        region = proof_region(prj.profile, center)
        base = Path(self._last_dir(key="lastExportDir"))
        file, _ = QFileDialog.getSaveFileName(self, "Druckprobe speichern", str(base / "Druckprobe.pdf"), "PDF (*.pdf)")
        if not file:
            return
        path = Path(file)
        if path.suffix.lower() != ".pdf":
            path = path.with_suffix(".pdf")
        layout, photos, crops = prj.render_inputs(self.infos, self.canvas.faces)
        self.statusBar().showMessage("Druckprobe wird in voller Auflösung berechnet …")
        self.setCursor(Qt.CursorShape.BusyCursor)

        def done(_region):
            self.unsetCursor()
            self.statusBar().showMessage(f"Druckprobe gespeichert: {path.name}", 10000)
            QMessageBox.information(
                self, "Druckprobe",
                f"Gespeichert: {path}\n\nAusschnitt {region.w:.0f} × {region.h:.0f} mm "
                f"{'um das gewählte Foto' if sel >= 0 else 'aus der Seitenmitte'}.\n"
                "Mit „Tatsächlicher Größe“ (100 %) drucken und den 50-mm-Balken nachmessen – "
                "so siehst du Schärfe und Farben wie im fertigen Kalender.",
            )

        def failed(msg):
            self.unsetCursor()
            QMessageBox.warning(self, "Druckprobe", f"Druckprobe fehlgeschlagen:\n{msg}")

        run_async(proof_sheet, path, prj.profile, layout, photos, crops, deepcopy(prj.style), center,
                  on_done=done, on_error=failed)

    def _photo_label(self, path: Path) -> str:
        parts = [path.name]
        q = self.ratings.get(path)
        if q is not None:
            if q.group is not None and q.best_in_group:
                parts.append("bestes der Serie")
            parts.append(f"Qualität {q.score:.0f}")
        info = self.infos.get(path)
        if info is not None and info.taken is not None:
            parts.append(info.taken.strftime("%H:%M"))
        return " · ".join(parts)

    def replace_cell(self, index: int, path: Path) -> None:
        """Put another photo into a cell; the previous one goes back to the pool."""
        if not 0 <= index < len(self.project.cells):
            return
        self.change("Foto ersetzen", lambda: self.project.place_photo(index, path))
        self._refresh_pool()

    def set_freeform(self, on: bool | None = None) -> None:
        """Free arrangement: move, resize and rotate photos by hand. Edited photos
        are locked, so new photos and "Neu würfeln" arrange only the others."""
        if on is None or not isinstance(on, bool):
            on = self.act_free.isChecked()
        if on and self.project.layout_kind == "shape":
            self.statusBar().showMessage("In Formen (Herz …) gibt es keine Freiform.", 6000)
            on = False
        self.act_free.setChecked(on)
        self.free_btn.setChecked(on)
        self.canvas.set_freeform(on)

    def _on_geometry(self, index: int, rect0, angle0: float) -> None:
        prj = self.project
        if not 0 <= index < len(prj.cells):
            return
        cell = prj.cells[index]
        new_rect, new_angle = cell.rect, cell.angle
        cell.rect, cell.angle = rect0, angle0  # the snapshot "before" needs the old geometry

        def fn():
            c = prj.cells[index]
            c.rect, c.angle = new_rect, new_angle
            prj.locked.add(c.path)
            prj.layout_label = "Eigene Anordnung"

        self.change("Freiform", fn)

    def restack(self, index: int, front: bool) -> None:
        prj = self.project
        if not 0 <= index < len(prj.cells):
            return
        new = [index]
        self.change("Nach vorne" if front else "Nach hinten", lambda: new.__setitem__(0, prj.restack(index, front)))
        self.canvas.rebuild()
        self.canvas.select(new[0])

    def restack_selected(self, front: bool) -> None:
        if 0 <= self.canvas.selected < len(self.project.cells):
            self.restack(self.canvas.selected, front)

    def toggle_lock(self, index: int) -> None:
        """Locked cells keep place and size when the collage is arranged anew."""
        if not 0 <= index < len(self.project.cells):
            return
        if self.project.layout_kind == "shape":
            self.statusBar().showMessage("In Formen (Herz …) lassen sich Felder nicht sperren.", 6000)
            return
        path = self.project.cells[index].path
        if path in self.project.locked:
            self.change("Sperre aufheben", lambda: self.project.locked.discard(path))
        else:
            self.change("Feld sperren", lambda: self.project.locked.add(path))
            self.statusBar().showMessage(
                "Feld gesperrt: „Neu würfeln“, andere Layout-Arten und neue Fotos verteilen nur noch die übrigen Felder.", 8000
            )

    def toggle_lock_selected(self) -> None:
        if self.canvas.selected >= 0:
            self.toggle_lock(self.canvas.selected)

    def unlock_all(self) -> None:
        if self.project.locked:
            self.change("Alle Sperren aufheben", self.project.locked.clear)

    def edit_caption(self, index: int) -> None:
        """Text on the white strip of a polaroid card."""
        if not 0 <= index < len(self.project.cells):
            return
        path = self.project.cells[index].path
        old = self.project.captions.get(path, "")
        text, ok = QInputDialog.getText(self, "Beschriftung", f"Text auf der Polaroid-Karte ({path.name}):", text=old)
        if not ok or text.strip() == old:
            return

        def fn():
            if text.strip():
                self.project.captions[path] = text.strip()
            else:
                self.project.captions.pop(path, None)

        self.change("Beschriftung", fn)

    def _selected_cell_path(self) -> Path | None:
        i = self.canvas.selected
        if 0 <= i < len(self.project.cells):
            return self.project.cells[i].path
        return None

    def reset_crop(self) -> None:
        path = self._selected_cell_path()
        if path is not None and path in self.project.crops:
            self.change("Ausschnitt zurücksetzen", lambda: self.project.crops.pop(path, None))

    def remove_selected_cell(self) -> None:
        path = self._selected_cell_path()
        if path is not None:
            self.remove_from_collage([path])

    def toggle_focus_selected(self) -> None:
        path = self._selected_cell_path()
        if path is not None:
            self._toggle_focus(path)

    # ================================================================ folder watching
    def _watch_current(self) -> None:
        """Watch the folder of the current page and, in a calendar, the shared folder."""
        folders = list(self.project.folders())
        if self.calendar is not None:
            folders += self.calendar.shared_folders
        dirs = self._watcher.directories()
        if dirs:
            self._watcher.removePaths(dirs)
        for folder in dict.fromkeys(f for f in folders if f is not None and f.is_dir()):
            self._watcher.addPath(str(folder))

    def _check_folder(self) -> None:
        self._check_shared_folder()
        self._check_page_folder()

    def _check_shared_folder(self) -> None:
        if self.calendar is not None:
            for folder in list(self.calendar.shared_folders):
                self._check_one_shared_folder(folder)

    def _check_one_shared_folder(self, folder: Path) -> None:
        """Calendar: new photos in a shared folder go into every page's pool."""
        cal = self.calendar
        if not folder.is_dir():
            return
        current = set(scan_folder(folder))
        known = {p for p in cal.shared if p.parent == folder}
        dismissed = set().union(*(page.dismissed for page in cal.pages))
        new = sorted(p for p in current - known if p not in self._ignored_files and p not in dismissed)
        gone = sorted(known - current)
        if not new and not gone:
            return
        infos, _ = read_infos(new)
        self.infos.update(infos)
        new = [p for p in new if p in self.infos]
        used_gone = [p for p in gone if p in self.project.active_photos()]

        def fn():
            cal.remove_shared(gone)
            for page in cal.pages:
                page.remove_photos(gone)
            cal.add_shared(new, self.infos)

        self.change("Ordner aktualisiert", fn, relayout=bool(used_gone))
        for p in new:
            self.proxies.request(p)
        self.analyze(new)
        self._refresh_pool()
        parts = []
        if new:
            parts.append(f"{len(new)} neue Fotos auf allen Seiten")
        if gone:
            parts.append(f"{len(gone)} gelöscht")
        self.statusBar().showMessage(f"Ordner „{folder.name}“: {', '.join(parts)}.", 10000)

    def _check_page_folder(self) -> None:
        for folder in self.project.folders():
            self._check_one_page_folder(folder)

    def _check_one_page_folder(self, folder: Path) -> None:
        """New photos in a watched folder go into the pool; deleted ones disappear."""
        if not folder.is_dir():
            return
        current = set(scan_folder(folder))
        known = {p for p in self.project.photos if p.parent == folder}
        new = sorted(p for p in current - known if p not in self._ignored_files and p not in self.project.dismissed)
        gone = sorted(p for p in known - current)
        if not new and not gone:
            return
        infos, _ = read_infos(new)
        self.infos.update(infos)
        new = [p for p in new if p in self.infos]
        used_gone = [p for p in gone if p not in self.project.excluded]

        def fn():
            self.project.remove_photos(gone)
            self.project.add_photos(new, self.infos, self._scores(), use=False)

        self.change("Ordner aktualisiert", fn, relayout=bool(used_gone))
        for p in new:
            self.proxies.request(p)
        self.analyze(new)
        self._refresh_pool()
        parts = []
        if new:
            parts.append(f"{len(new)} neue{'s' if len(new) == 1 else ''} Foto{'s' if len(new) != 1 else ''} im Fotopool")
        if gone:
            parts.append(f"{len(gone)} gelöscht")
        self.statusBar().showMessage(f"Ordner „{folder.name}“: {', '.join(parts)}.", 10000)

    # ================================================================ project files
    def _new_project_state(self) -> None:
        profile = self.project.profile
        style = deepcopy(self.project.style)
        th = deepcopy(self.project.thresholds)
        self.project = Project(profile=profile, style=style, thresholds=th, quality=self.project.quality)
        self.calendar = None
        self.project_path = None
        self.clear_recovery()
        self.suggestions, self.suggestion_paths = [], []
        self.ratings = {}
        self.pool.set_quality({})
        self._ignored_files.clear()
        self._watch_current()
        self.undo.clear()
        self._sync_controls()
        self._refresh_all()

    def new_project(self) -> None:
        if self._maybe_save():
            self._new_project_state()

    # ================================================================ autosave
    def autosave(self) -> bool:
        """Keep a copy of unsaved changes (see :func:`recovery_path`)."""
        try:
            if self.undo.isClean() or self._autosaved_at == self.undo.index():
                return False
        except RuntimeError:  # during shutdown
            return False
        doc = self._doc()
        if (self.calendar.is_empty() if self.calendar is not None else not self.project.photos):
            return False
        path = recovery_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            data = doc.to_dict(base=path.parent.resolve())
            data["autosave"] = {
                "project_path": str(self.project_path) if self.project_path else None,
                "time": datetime.now().isoformat(timespec="seconds"),
            }
            tmp = path.with_name(f".{path.name}.tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, path)
        except OSError as exc:
            self.statusBar().showMessage(f"Automatisches Speichern fehlgeschlagen: {exc}", 8000)
            return False
        self._autosaved_at = self.undo.index()
        return True

    def clear_recovery(self) -> None:
        self._autosaved_at = None
        try:
            recovery_path().unlink()
        except OSError:
            pass

    def offer_recovery(self) -> bool:
        """After a crash: offer to restore the autosaved changes. True if restored."""
        path = recovery_path()
        if not path.exists():
            return False
        try:
            with open(path, encoding="utf-8") as f:
                meta = json.load(f).get("autosave", {})
            when = datetime.fromisoformat(meta.get("time", "")).strftime("%d.%m.%Y %H:%M")
        except (OSError, ValueError, AttributeError):
            meta, when = {}, "?"
        original = meta.get("project_path")
        where = f"Projekt „{Path(original).name}“" if original else "ein ungespeichertes Projekt"
        r = QMessageBox.question(
            self,
            "Wiederherstellen",
            f"Collagen wurde nicht ordnungsgemäß beendet.\n\n"
            f"Ungespeicherte Änderungen an {where} vom {when} wiederherstellen?",
        )
        if r != QMessageBox.StandardButton.Yes:
            self.clear_recovery()
            return False
        try:
            doc = load_document(path)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            QMessageBox.critical(self, "Wiederherstellen", f"Wiederherstellen fehlgeschlagen:\n{exc}")
            return False
        if not self._show_document(doc, Path(original) if original else None):
            return False
        self.undo.resetClean()  # unsaved until the user saves
        self._update_title()
        self.statusBar().showMessage("Änderungen wiederhergestellt – bitte speichern.", 10000)
        return True

    def open_project(self, path: Path) -> None:
        try:
            doc = load_document(path)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            QMessageBox.critical(self, "Projekt öffnen", f"Das Projekt konnte nicht geöffnet werden:\n{exc}")
            return
        if self._show_document(doc, Path(path)):
            self.clear_recovery()

    def _read_infos_shown(self, paths: list[Path], title: str) -> tuple[dict, list] | None:
        """``read_infos`` in the background with a progress window: over the network
        that can take a while, and the window must keep saying that it works.
        None if the user cancelled."""
        if not paths:
            return {}, []
        dlg = QProgressDialog(f"Lese {len(paths)} Fotos …", "Abbrechen", 0, len(paths), self)
        dlg.setWindowTitle(title)
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(300)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.setValue(0)
        stop = threading.Event()
        dlg.canceled.connect(stop.set)
        loop = QEventLoop()
        dlg.canceled.connect(loop.quit)  # do not wait for a photo stuck on the network
        out: dict = {}
        started = time.monotonic()

        def progress(done: int, total: int) -> None:
            dlg.setValue(done)
            text = f"Lese Fotos … {done} von {total}"
            if time.monotonic() - started > 3:
                text += "\nLiegen die Fotos auf dem NAS, dauert das etwas."
            dlg.setLabelText(text)

        def done(result) -> None:
            out["result"] = result
            loop.quit()

        def failed(msg: str) -> None:
            out["error"] = msg
            loop.quit()

        run_async(read_infos, paths, cancelled=stop.is_set, on_done=done, on_error=failed, on_progress=progress)
        if "result" not in out and "error" not in out:
            loop.exec()
        cancelled = stop.is_set()
        dlg.canceled.disconnect(stop.set)  # closing the dialog counts as "cancel" for Qt
        dlg.canceled.disconnect(loop.quit)
        dlg.close()
        dlg.deleteLater()
        if cancelled:
            return None
        if "error" in out:
            return {}, list(paths)
        return out["result"]

    def _show_document(self, doc, path: Path | None) -> bool:
        """Show an opened project; False if the user cancelled while its photos were read."""
        photos = doc.all_photos() if isinstance(doc, Calendar) else list(doc.photos)
        got = self._read_infos_shown(photos, f"„{path.stem}“ öffnen" if path is not None else "Projekt öffnen")
        if got is None:
            self.statusBar().showMessage("Öffnen abgebrochen.", 6000)
            return False
        infos, unread = got
        if isinstance(doc, Calendar):
            self.calendar, self.project = doc, doc.page
        else:
            self.calendar, self.project = None, doc
        self.project_path = path
        self.infos = dict(infos)
        for p in self.project.photos:
            if p in infos:
                self.proxies.request(p)
        self.ratings = {}
        self.analyze(list(infos))
        self.undo.clear()
        self._watch_current()
        self._sync_controls()
        self._refresh_all()
        # suggestion list only; cells stay as saved (unless the page needs a new layout)
        self.compute_layout(apply=self.calendar is not None and self.project.needs_relayout())
        missing = [p for p in unread if not p.exists()]
        n_pages = sum(1 for page in self.calendar.pages if page.cells) if self.calendar is not None else 0
        self.statusBar().showMessage(
            f"Geöffnet: {len(infos)} Fotos" + (f" auf {n_pages} Kalenderblättern" if n_pages else "") + ".", 8000)
        if missing:
            r = QMessageBox.question(
                self,
                "Fehlende Fotos",
                f"{len(missing)} Fotos wurden nicht gefunden (z. B. {missing[0].name}).\n"
                "Ordner auswählen, in dem nach ihnen gesucht werden soll?",
            )
            if r == QMessageBox.StandardButton.Yes:
                self.relink_dialog()
        QTimer.singleShot(0, self._check_folder)
        return True

    def open_project_dialog(self) -> None:
        if not self._maybe_save():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Projekt öffnen", self._last_dir(), f"Collagen-Projekt (*{FILE_SUFFIX})")
        if path:
            self.open_project(Path(path))

    def save_project(self) -> bool:
        if self.project_path is None:
            return self.save_project_as()
        try:
            self._doc().save(self.project_path)
        except OSError as exc:
            QMessageBox.critical(self, "Speichern", f"Speichern fehlgeschlagen:\n{exc}")
            return False
        self.undo.setClean()
        self.clear_recovery()
        self.statusBar().showMessage(f"Gespeichert: {self.project_path}", 5000)
        self._update_title()
        return True

    def save_project_as(self) -> bool:
        folder = self.calendar.root if self.calendar is not None else self.project.watch_folder
        fallback = "Kalender" if self.calendar is not None else "Collage"
        default = (folder.parent / f"{folder.name}{FILE_SUFFIX}") if folder else Path(self._last_dir()) / f"{fallback}{FILE_SUFFIX}"
        path, _ = QFileDialog.getSaveFileName(self, "Projekt speichern", str(default), f"Collagen-Projekt (*{FILE_SUFFIX})")
        if not path:
            return False
        if not path.endswith(FILE_SUFFIX):
            path += FILE_SUFFIX
        self.project_path = Path(path)
        return self.save_project()

    def relink_dialog(self) -> None:
        missing = self._doc().missing_files()
        if not missing:
            QMessageBox.information(self, "Neu verknüpfen", "Alle Fotos sind vorhanden.")
            return
        folder = QFileDialog.getExistingDirectory(self, "Ordner mit den verschobenen Fotos wählen", self._last_dir())
        if not folder:
            return
        found: dict = {}

        def fn():
            found.update(self._doc().relink(Path(folder)))

        self.change("Fotos neu verknüpfen", fn)
        infos, _ = read_infos(list(found.values()))
        self.infos.update(infos)
        for p in infos:
            self.proxies.request(p)
        self.analyze(list(infos))
        self._refresh_all()
        rest = len(self._doc().missing_files())
        QMessageBox.information(
            self, "Neu verknüpfen", f"{len(found)} Fotos gefunden." + (f" {rest} fehlen weiterhin." if rest else "")
        )

    def _maybe_save(self) -> bool:
        empty = self.calendar.is_empty() if self.calendar is not None else not self.project.photos
        if self.undo.isClean() or empty:
            return True
        r = QMessageBox.question(
            self,
            "Ungespeicherte Änderungen",
            "Das Projekt wurde geändert. Jetzt speichern?",
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
        )
        if r == QMessageBox.StandardButton.Save:
            return self.save_project()
        return r == QMessageBox.StandardButton.Discard

    # ================================================================ export
    def export_dialog(self) -> None:
        if not self.project.cells:
            QMessageBox.information(self, "Export", "Die Collage ist noch leer.")
            return
        missing = [c.path for c in self.project.cells if c.path not in self.infos or not c.path.exists()]
        if missing:
            QMessageBox.warning(self, "Export", f"{len(missing)} Fotos fehlen. Bitte zuerst neu verknüpfen.")
            return
        folder = self.project.watch_folder
        base = folder.parent if folder else Path(self._last_dir(key="lastExportDir"))
        name = f"{folder.name}.jpg" if folder else "Collage.jpg"
        if self.calendar is not None:
            name = f"{page_stem(self.calendar.current)}.jpg"
            root = self.calendar.root
            if root is not None:
                base = root / "Export" if (root / "Export").is_dir() else root
        last = self.settings.value("lastExportDir")
        if last and not folder:
            base = Path(last)
        path, _ = QFileDialog.getSaveFileName(self, "Collage exportieren", str(base / name), "JPEG (*.jpg *.jpeg);;PNG (*.png)")
        if not path:
            return
        path = Path(path)
        if path.suffix.lower() not in (".jpg", ".jpeg", ".png"):
            path = path.with_suffix(".jpg")
        if folder and path.parent == folder:
            self._ignored_files.add(path)
        self.settings.setValue("lastExportDir", str(path.parent))

        layout, photos, crops = self.project.render_inputs(self.infos, self.canvas.faces)
        dlg = QProgressDialog("Collage wird in voller Auflösung berechnet …", None, 0, len(layout.cells), self)
        dlg.setWindowTitle("Export")
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setValue(0)
        self.export_btn.setEnabled(False)

        def done(report):
            dlg.close()
            self.export_btn.setEnabled(True)
            w = report.worst
            text = report.text()
            if w is not None and w.status != "green":
                text += "\n\nHinweis: Mindestens ein Foto liegt unter der Ampel-Schwelle für Grün."
            QMessageBox.information(self, "Export abgeschlossen", text)
            self.statusBar().showMessage(f"Exportiert: {report.path}", 8000)

        def failed(msg):
            dlg.close()
            self.export_btn.setEnabled(True)
            QMessageBox.critical(self, "Export fehlgeschlagen", msg)

        run_async(
            export,
            path,
            deepcopy(self.project.profile),
            layout,
            photos,
            crops,
            deepcopy(self.project.style),
            self.project.quality,
            deepcopy(self.project.thresholds),
            on_done=done,
            on_error=failed,
            on_progress=lambda d, t: dlg.setValue(d),
        )

    # ================================================================ calendar
    def _doc(self):
        """What is saved: the calendar, or the single collage."""
        return self.calendar if self.calendar is not None else self.project

    def _all_photos(self) -> list[Path]:
        return self.calendar.all_photos() if self.calendar is not None else list(self.project.photos)

    def new_calendar(self) -> None:
        if not self._maybe_save():
            return
        dlg = NewCalendarDialog(self._last_dir(), self)
        if not dlg.exec():
            return
        root = dlg.root()
        template = self.project
        if root is None:
            self._set_calendar(Calendar.from_template(template), {})
            self.statusBar().showMessage("Leerer Kalender angelegt. Jeder Seite mit „Ordner öffnen“ einen Ordner zuweisen.", 10000)
            return
        if not root.is_dir():
            QMessageBox.warning(self, "Neuer Kalender", f"Ordner nicht gefunden:\n{root}")
            return
        self.settings.setValue("lastDir", str(root))
        self.setCursor(Qt.CursorShape.WaitCursor)
        try:
            imp = build_calendar(root, dlg.mode(), template, dlg.year.value() or None, dlg.use.isChecked())
        finally:
            self.unsetCursor()
        self._set_calendar(imp.calendar, imp.infos)
        if not imp.found:
            QMessageBox.information(
                self, "Neuer Kalender",
                "Es wurden keine Fotos zugeordnet. Du kannst jeder Seite mit „Ordner öffnen“ einen Ordner zuweisen.",
            )
            return
        msg = f"Kalender angelegt: {len(imp.found)} Seiten mit Fotos."
        if imp.unassigned:
            msg += f" {len(imp.unassigned)} Fotos ohne passendes Datum liegen im Fotopool des Deckblatts."
        if imp.failed:
            msg += f" {len(imp.failed)} Dateien konnten nicht gelesen werden."
        self.statusBar().showMessage(msg, 12000)

    def _set_calendar(self, cal: Calendar, infos: dict, path: Path | None = None) -> None:
        self.calendar, self.project = cal, cal.page
        self.project_path = path
        self.clear_recovery()
        self.infos.update(infos)
        self.suggestions, self.suggestion_paths = [], []
        self.ratings = {}
        self.pool.set_quality({})
        self._ignored_files.clear()
        stale = [p for p in cal.pages if p is not self.project and p.needs_relayout()]
        if stale:
            dlg = QProgressDialog("Seiten werden angeordnet …", None, 0, len(stale), self)
            dlg.setWindowModality(Qt.WindowModality.WindowModal)
            dlg.setMinimumDuration(400)
            for n, page in enumerate(stale):
                dlg.setValue(n)
                page.relayout(self.infos, self.canvas.faces)
            dlg.close()
        for p in self.project.photos:
            self.proxies.request(p)
        self.analyze(self._all_photos())
        self.undo.clear()
        self._watch_current()
        self._sync_controls()
        self._refresh_all()
        self.compute_layout(apply=self.project.needs_relayout())

    def show_page(self, index: int) -> None:
        cal = self.calendar
        if cal is None or not 0 <= index < PAGE_COUNT or index == cal.current:
            return
        if self._layout_running or self._pending_cmd is not None:
            # finish the layout of the page we leave before its result would be dropped
            self.project.relayout(self.infos, self.canvas.faces)
            self._layout_gen += 1
            self._layout_running = False
            cmd = self._pending_cmd
            if cmd is not None and self.undo.count() and self.undo.command(self.undo.index() - 1) is cmd:
                cmd.after = self.state()
            self._pending_cmd = None
            self.layout_busy.setText("")
        cal.current = index
        self.project = cal.page
        self.suggestions, self.suggestion_paths = [], []
        self.canvas.select(-1)
        for p in self.project.photos:
            self.proxies.request(p)
        self._watch_current()
        self._reassess()
        self._sync_controls()
        self._refresh_all()
        self.compute_layout(apply=self.project.needs_relayout())
        QTimer.singleShot(0, self._check_folder)

    def step_page(self, delta: int) -> None:
        if self.calendar is not None:
            self.show_page((self.calendar.current + delta) % PAGE_COUNT)

    def _photos_to_page(self, paths: list[Path], index: int) -> None:
        """Photos dragged from the pool onto another page: used there as well."""
        cal = self.calendar
        if cal is None or index == cal.current:
            return
        paths = [p for p in paths if p in self.infos]
        target = cal.pages[index]
        new = [p for p in paths if p not in target.active_photos()]
        if not new:
            return

        def fn():
            target.add_photos(new, self.infos, use=True)
            target.excluded.difference_update(new)
            self.setCursor(Qt.CursorShape.WaitCursor)
            try:
                target.relayout(self.infos, self.canvas.faces)
            finally:
                self.unsetCursor()

        self.change(f"Fotos nach {PAGE_NAMES[index]}", fn)
        self.statusBar().showMessage(
            f"{len(new)} Foto{'s' if len(new) != 1 else ''} auch auf der Seite „{PAGE_NAMES[index]}“ verwendet.", 8000
        )

    def _on_check_dupes(self, v: bool) -> None:
        if self.calendar is not None and self.calendar.check_duplicates != v:
            self.change("Doppelte Fotos melden", lambda: setattr(self.calendar, "check_duplicates", v))

    def _page_marks(self) -> dict[int, tuple]:
        """Per page: worst ampel status and whether it holds duplicate photos."""
        cal = self.calendar
        dup_pages: set[int] = set()
        if cal.check_duplicates:
            for pages in cal.duplicates().values():
                dup_pages.update(pages)
        marks = {}
        for i, page in enumerate(cal.pages):
            dpis = page.cell_dpis(self.infos)
            status = page.thresholds.status(min(dpis)) if dpis else None
            marks[i] = (status, i in dup_pages)
        return marks

    def _update_calendar_ui(self) -> None:
        cal = self.calendar
        on = cal is not None
        self.page_bar.setVisible(on)
        self.g_cal.setVisible(on)
        for a in (self.act_cal_export, self.act_overview, self.act_prev, self.act_next):
            a.setEnabled(on)
        if not on:
            self.page_warn.hide()
            self.pool_dock.setWindowTitle("Fotopool")
            self.photo_tabs.setTabText(0, "Fotopool")
            self.export_btn.setText("Exportieren …")
            self.empty_hint.setText(
                "<h2>Fotos hierher ziehen</h2>"
                "<p>Ordner oder Fotos aus dem Dateimanager ins Fenster ziehen,<br>"
                "oder <b>Datei → Ordner öffnen …</b> (Strg+O).</p>"
                "<p>Für einen ganzen Kalender: <b>Datei → Neuer Kalender …</b></p>"
            )
            return
        name = PAGE_NAMES[cal.current]
        self.page_label.setText(f"<b>{name}</b> ({cal.current + 1}/{PAGE_COUNT})")
        self.pool_dock.setWindowTitle(f"Fotopool – {name}")
        self.photo_tabs.setTabText(0, f"Fotopool – {SHORT_NAMES[cal.current]}")
        self.export_btn.setText(f"Seite „{name}“ exportieren …")
        self.chk_dupes.blockSignals(True)
        self.chk_dupes.setChecked(cal.check_duplicates)
        self.chk_dupes.blockSignals(False)
        self.empty_hint.setText(
            f"<h2>Fotos für „{name}“ hierher ziehen</h2>"
            "<p>Ordner oder Fotos aus dem Dateimanager ins Fenster ziehen,<br>"
            f"oder <b>Datei → Ordner öffnen …</b> weist der Seite „{name}“ einen Ordner zu.</p>"
        )
        self.page_bar.infos = self.infos
        self.page_bar.set_calendar(cal, self._page_marks())
        dupes = cal.duplicates_on(cal.current) if cal.check_duplicates else {}
        if dupes:
            items = [f"{p.name} ({', '.join(PAGE_NAMES[i] for i in pages)})" for p, pages in list(dupes.items())[:4]]
            more = f" und {len(dupes) - 4} weitere" if len(dupes) > 4 else ""
            n = len(dupes)
            self.page_warn.setText(
                f"<span style='color:{warn_color()}'>⚠ {n} Foto{'s' if n != 1 else ''} auf dieser Seite "
                f"{'kommen' if n != 1 else 'kommt'} auch auf anderen Seiten vor:</span> {'; '.join(items)}{more}"
            )
            self.page_warn.show()
        else:
            self.page_warn.hide()

    def show_overview(self) -> None:
        if self.calendar is None:
            return
        dlg = OverviewDialog(self.calendar, self.thumbs, self._page_marks(), self, self.infos, self.canvas.faces)
        if dlg.exec() and dlg.chosen >= 0:
            self.show_page(dlg.chosen)

    def export_calendar_dialog(self) -> None:
        cal = self.calendar
        if cal is None:
            return
        pages = [i for i, p in enumerate(cal.pages) if p.cells or p.active_photos()]
        if not pages:
            QMessageBox.information(self, "Kalender exportieren", "Noch keine Seite enthält Fotos.")
            return
        start = str(cal.root / "Export") if cal.root is not None else self._last_dir(key="lastExportDir")
        folder = QFileDialog.getExistingDirectory(self, "Zielordner für die Kalenderseiten", start)
        if not folder:
            return
        folder_path = Path(folder)
        existing = [folder_path / f"{page_stem(i)}.jpg" for i in pages if (folder_path / f"{page_stem(i)}.jpg").exists()]
        if existing:
            r = QMessageBox.question(
                self, "Kalender exportieren",
                f"{len(existing)} Dateien gibt es dort schon (z. B. {existing[0].name}). Überschreiben?",
            )
            if r != QMessageBox.StandardButton.Yes:
                return
        empty = [PAGE_NAMES[i] for i in range(PAGE_COUNT) if i not in pages]
        self.settings.setValue("lastExportDir", str(folder_path))
        for page in cal.pages:
            if page.watch_folder is not None and page.watch_folder == folder_path:
                self._ignored_files.update(folder_path / f"{page_stem(i)}.jpg" for i in pages)
        dlg = QProgressDialog("Kalenderseiten werden in voller Auflösung berechnet …", None, 0, len(pages), self)
        dlg.setWindowTitle("Kalender exportieren")
        dlg.setWindowModality(Qt.WindowModality.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setValue(0)
        self.cal_export_btn.setEnabled(False)

        def done(results):
            dlg.close()
            self.cal_export_btn.setEnabled(True)
            text = export_summary(results, folder_path)
            if empty:
                text += "\n\nOhne Fotos (nicht exportiert): " + ", ".join(empty)
            if any(r.report is not None and r.report.worst is not None and r.report.worst.status != "green" for r in results):
                text += "\n\nHinweis: Auf mindestens einer Seite liegt ein Foto unter der Ampel-Schwelle für Grün."
            QMessageBox.information(self, "Kalender exportiert", text)
            self.statusBar().showMessage(f"Kalender exportiert nach {folder_path}", 8000)

        def failed(msg):
            dlg.close()
            self.cal_export_btn.setEnabled(True)
            QMessageBox.critical(self, "Export fehlgeschlagen", msg)

        run_async(
            export_calendar,
            folder_path,
            deepcopy(cal),
            dict(self.infos),
            faces=dict(self.canvas.faces),
            on_done=done,
            on_error=failed,
            on_progress=lambda d, t: dlg.setValue(d),
        )

    # ================================================================ refresh
    def _sync_controls(self) -> None:
        """Copy project values into the widgets without emitting changes."""
        prj = self.project
        widgets = [
            self.kind_combo, self.keep_order, self.order_combo, self.gap, self.margin, self.border, self.radius,
            self.bg_kind, self.bg_angle, self.th_green, self.th_yellow, self.quality, self.columns_spin,
            self.shape_combo, self.shape_text, self.angle_spin, self.shadow, self.smart_crop, self.deco_combo,
        ]
        for w in widgets:
            w.blockSignals(True)
        self.kind_combo.setCurrentIndex(max(0, self.kind_combo.findData(prj.layout_kind)))
        self.keep_order.setChecked(prj.keep_order)
        self.order_combo.setCurrentIndex(max(0, self.order_combo.findData(prj.order)))
        self.gap.setValue(prj.style.gap_mm)
        self.margin.setValue(prj.style.margin_mm)
        self.border.setValue(prj.style.border_mm)
        self.radius.setValue(prj.style.radius_mm)
        self.shadow.setChecked(prj.style.shadow)
        self.deco_combo.setCurrentIndex(max(0, self.deco_combo.findData(prj.style.deco)))
        self.adjust_panel.set_adjust(prj.style.adjust)
        self.smart_crop.setChecked(prj.style.smart_crop)
        self.shape_text.setText(prj.shape_spec.text)
        self.angle_spin.setValue(int(prj.max_angle))
        self.columns_spin.setValue(prj.columns)
        set_button_color(self.border_color, prj.style.border_color)
        bg = prj.style.background
        self.bg_kind.setCurrentIndex(max(0, self.bg_kind.findData(bg.kind)))
        set_button_color(self.bg_color, bg.color)
        set_button_color(self.bg_color2, bg.color2)
        self.bg_angle.setValue(int(bg.angle))
        self.th_green.setValue(int(prj.thresholds.green))
        self.th_yellow.setValue(int(prj.thresholds.yellow))
        self.quality.setValue(prj.quality)
        for w in widgets:
            w.blockSignals(False)
        self._fill_profiles()
        self._sync_shape_combo()
        self._update_bg_widgets()
        self._refresh_pool()

    def _update_kind_widgets(self) -> None:
        kind = self.kind_combo.currentData()
        grid = kind == "grid"
        self.columns_spin.setVisible(grid)
        self.columns_label.setVisible(grid)
        shape = kind == "shape"
        self.shape_combo.setVisible(shape)
        self.shape_label.setVisible(shape)
        text = shape and self.shape_combo.currentData() == "text"
        self.shape_text.setVisible(text)
        self.shape_text_label.setVisible(text)
        free = kind in FREE_KINDS
        self.angle_spin.setVisible(free)
        self.angle_label.setVisible(free)

    def _update_bg_widgets(self) -> None:
        kind = self.bg_kind.currentData()
        self.bg_color2.setVisible(kind == "gradient")
        self.bg_angle.setVisible(kind == "gradient")
        self.bg_color.setVisible(kind in ("color", "gradient"))
        self.bg_colors_label.setVisible(kind in ("color", "gradient"))
        self.bg_image_btn.setVisible(kind == "image")
        self.bg_blur_btn.setVisible(kind == "blur")

    def _apply_theme(self) -> None:
        self.pool_hint.setStyleSheet(muted_style(9))
        self.profile_info.setStyleSheet(muted_style())
        self.layout_busy.setStyleSheet(muted_style())

    def changeEvent(self, event) -> None:
        from PySide6.QtCore import QEvent

        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.ApplicationPaletteChange, QEvent.Type.StyleChange):
            self._apply_theme()
            self._update_pool_label()
        super().changeEvent(event)

    def _refresh_all(self, rebuild: bool = True) -> None:
        prj = self.project
        if rebuild or len(self.canvas._cells) != len(prj.cells) or self.canvas.project is not prj:
            self.canvas.set_project(prj, self.infos)
        else:
            self.canvas.refresh()
        self.canvas._bg.update()
        self.pool.update_state(set(prj.active_photos()), prj.focus)
        self._update_elsewhere()
        if not self._analysis_running:
            self._update_pool_label()
        w, h = prj.profile.size_px
        self.profile_info.setText(f"{prj.profile.width_mm:g} × {prj.profile.height_mm:g} mm · {w} × {h} px")
        self.empty_hint.setVisible(not prj.photos)
        self._position_hint()
        self._refresh_suggestion_thumbs()
        self._update_ampel()
        self._update_calendar_ui()
        self._update_title()

    def _position_hint(self) -> None:
        self.empty_hint.resize(self.canvas.size())
        self.empty_hint.move(0, 0)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._position_hint()

    def _update_ampel(self) -> None:
        dpis = self.canvas.cell_dpis()
        if not dpis:
            self.ampel_label.setText("Noch keine Fotos in der Collage.")
            self.status_ampel.setText("")
            return
        th = self.project.thresholds
        worst_i, worst = min(dpis, key=lambda x: x[1])
        status = th.status(worst)
        if worst_i >= len(self.project.cells):  # canvas not rebuilt yet
            return
        name = self.project.cells[worst_i].path.name
        counts = {s: sum(1 for _, d in dpis if th.status(d) == s) for s in ("green", "yellow", "red")}
        color = STATUS_COLORS[status].name()
        self.ampel_label.setText(
            f"<span style='color:{color}; font-size:16pt;'>●</span> <b>Gesamt: {STATUS_LABELS[status]}</b><br>"
            f"Schlechtestes Foto: {name} – {worst:.0f} dpi<br>"
            f"grün {counts['green']} · gelb {counts['yellow']} · rot {counts['red']}"
        )
        self.status_ampel.setText(f"<span style='color:{color}'>●</span> {STATUS_LABELS[status]} · min. {worst:.0f} dpi")

    def _refresh_suggestion_thumbs(self) -> None:
        self.sugg_list.clear()
        prj = self.project
        for i, lay in enumerate(self.suggestions):
            pix = layout_pixmap(prj, lay, self.suggestion_paths, self.proxies, 96,
                                crop_source(prj, self.infos, self.canvas.faces))
            item = QListWidgetItem(QIcon(pix), lay.label)
            item.setToolTip(f"{lay.label} – Bewertung {lay.score:.2f} (kleiner ist besser)")
            self.sugg_list.addItem(item)
            if i == prj.variant:
                item.setSelected(True)

    def _update_title(self) -> None:
        try:
            clean = self.undo.isClean()
        except RuntimeError:  # during shutdown
            return
        dirty = "" if clean else " •"
        if self.calendar is not None:
            root = self.calendar.root
            name = self.project_path.name if self.project_path else (root.name if root else "Neuer Kalender")
            self.setWindowTitle(f"{name}: {PAGE_NAMES[self.calendar.current]}{dirty} – {APP_TITLE}")
            return
        name = self.project_path.name if self.project_path else (
            self.project.watch_folder.name if self.project.watch_folder else "Neues Projekt"
        )
        self.setWindowTitle(f"{name}{dirty} – {APP_TITLE}")

    def _last_dir(self, key: str = "lastDir") -> str:
        return str(self.settings.value(key, str(Path.home() / "Bilder" if (Path.home() / "Bilder").is_dir() else Path.home())))

    def about(self) -> None:
        QMessageBox.about(
            self,
            "Über Collagen",
            f"<h3>Collagen {__version__}</h3><p>Druckfertige Foto-Collagen für Kalender.</p>"
            "<p>Läuft komplett offline. Originalfotos werden nie verändert.</p>",
        )

    def _ask_unused_on_close(self, count: int) -> str:
        """On closing: "remove", "keep" or "cancel" for the ``count`` unused photos in the pool."""
        where = "auf keinem Kalenderblatt verwendet werden" if self.calendar is not None else "nicht in der Collage sind"
        box = QMessageBox(self)
        box.setWindowTitle("Unbenutzte Fotos im Fotopool")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(
            f"Im Fotopool {'liegen' if count != 1 else 'liegt'} {count} Foto{'s' if count != 1 else ''}, "
            f"die {where}.\n\nSollen sie im Fotopool bleiben? Entfernte Fotos werden beim nächsten Öffnen "
            "nicht mehr geladen – das Projekt öffnet schneller. Die Fotos selbst bleiben auf der Festplatte, "
            "und ein beobachteter Ordner holt sie nicht zurück.")
        b_keep = box.addButton("Im Pool lassen", QMessageBox.ButtonRole.AcceptRole)
        b_remove = box.addButton(f"Entfernen ({count})", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Abbrechen", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(b_keep)
        box.exec()
        clicked = box.clickedButton()
        return "remove" if clicked == b_remove else "keep" if clicked == b_keep else "cancel"

    def _trim_pool_on_close(self) -> bool:
        """Ask whether the unused photos stay in the pool, so that the project does not
        load them again every time. False if the user cancels closing."""
        cal = self.calendar
        if cal is not None:
            count = 0 if cal.is_empty() else sum(len(u) for u in cal.unused_photos().values())
        else:
            count = len(self.project.unused_photos())
        if not count:
            return True
        choice = self._ask_unused_on_close(count)
        if choice != "remove":
            return choice == "keep"
        was_clean = self.undo.isClean()
        self.change("Unbenutzte Fotos entfernen",
                    lambda: cal.remove_unused() if cal is not None else self.project.remove_unused())
        if was_clean and self.project_path is not None:  # saved before: keep it that way, without asking again
            return self.save_project()
        return True

    def closeEvent(self, event) -> None:
        if not self._trim_pool_on_close() or not self._maybe_save():
            event.ignore()
            return
        self.clear_recovery()
        self._autosave_timer.stop()
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("windowState", self.saveState())
        if self._archive_panel is not None:
            self._archive_panel.shutdown()
        self.proxies.shutdown()
        event.accept()
