"""GUI tests (offscreen). They drive the main window like a user would."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")

from PIL import Image  # noqa: E402
from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


@pytest.fixture(scope="session")
def app():
    return QApplication.instance() or QApplication(["test"])


@pytest.fixture
def win(app, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    from PySide6.QtCore import QSettings

    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "qs"))
    from collagen.gui.mainwindow import MainWindow

    # closing must not stop at the question about unused photos (a modal dialog would block)
    monkeypatch.setattr(MainWindow, "_ask_unused_on_close", lambda self, count: "keep")
    w = MainWindow()
    w.resize(1400, 900)
    w.show()
    yield w
    w.undo.setClean()
    w.close()


def wait(app, cond, timeout=20.0):
    t = time.time()
    while time.time() - t < timeout:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    raise AssertionError("timeout")


def layout_ready(w):
    return lambda: bool(w.project.cells) and w.layout_busy.text() == "" and w._pending_cmd is None


def open_and_fill(app, w, folder):
    """Open a folder (photos land in the pool only), then put all into the collage."""
    w.open_folder(folder)
    assert w.project.cells == [] and len(w.project.excluded) == len(w.project.photos)
    w.add_all_btn.click()
    wait(app, layout_ready(w))


def test_open_folder_and_interact(app, win, photo_dir, tmp_path):
    w = win
    open_and_fill(app, w, photo_dir)
    assert len(w.project.cells) == 5
    assert w.undo.count() == 1
    wait(app, lambda: w.proxies.pending() == 0)

    # pan the crop of a cell with the mouse
    view = w.canvas
    item = view._cells[0]
    before = w.project.crops.get(item.cell.path)
    center = view.mapFromScene(item.rect().center())
    QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center)
    for dx in range(0, 60, 10):
        QTest.mouseMove(view.viewport(), center + QPoint(dx, 0))
    QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center + QPoint(60, 0))
    # a photo whose aspect equals its cell cannot move; zoom first then
    from collagen.core.render import Crop

    w._on_crop(0, Crop(2.0, 0.4, 0.5), True, before, False)
    assert w.undo.count() >= 1
    crop_path = item.cell.path

    # swap two cells, then undo / redo
    a, b = w.project.cells[0].path, w.project.cells[1].path
    w._on_swap(0, 1)
    assert w.project.cells[0].path == b
    w.undo.undo()
    assert w.project.cells[0].path == a
    w.undo.redo()
    assert w.project.cells[0].path == b
    assert crop_path in w.project.crops

    # take a photo out of the collage -> relayout with 4 photos; undo restores 5
    n_undo = w.undo.count()
    w._toggle_used([w.project.photos[0]])
    wait(app, layout_ready(w))
    assert len(w.project.cells) == 4
    assert w.undo.count() == n_undo + 1
    w.undo.undo()
    assert len(w.project.cells) == 5

    # re-roll changes the seed and keeps 5 cells
    w.reroll()
    wait(app, layout_ready(w))
    assert w.project.seed == 1 and len(w.project.cells) == 5

    # choose another suggestion
    if len(w.suggestions) > 1:
        w._on_suggestion(w.sugg_list.item(1))
        assert w.project.variant == 1

    # style change with merge
    w.gap.setValue(5.0)
    wait(app, layout_ready(w))
    w.gap.setValue(6.0)
    wait(app, layout_ready(w))
    assert w.project.style.gap_mm == 6.0

    # save (after a manual swap), reopen: the manual arrangement must survive
    w._on_swap(0, 2)
    w.project_path = tmp_path / "januar.collagen"
    assert w.save_project()
    cells = [(c.path, c.rect.to_list()) for c in w.project.cells]
    w.open_project(tmp_path / "januar.collagen")
    wait(app, lambda: w.layout_busy.text() == "" and bool(w.suggestions))
    for _ in range(20):
        app.processEvents()
    assert [(c.path, c.rect.to_list()) for c in w.project.cells] == cells


def test_open_project_shows_progress_and_can_be_cancelled(app, win, photo_dir, tmp_path, monkeypatch):
    """Photos on a slow network: opening shows progress, the window keeps
    responding, and "Abbrechen" keeps the project that was open."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QProgressDialog

    from collagen.core import project as project_mod

    w = win
    open_and_fill(app, w, photo_dir)
    path = tmp_path / "netz.collagen"
    w.project_path = path
    assert w.save_project()
    real = project_mod.read_info

    def slow(p):
        time.sleep(0.25)
        return real(p)

    monkeypatch.setattr(project_mod, "read_info", slow)
    ticks, seen = [], []
    timer = QTimer()
    timer.timeout.connect(lambda: ticks.append(1))
    timer.start(50)

    def look():
        dlg = next((d for d in w.findChildren(QProgressDialog) if d.isVisible()), None)
        if dlg is not None:
            seen.append(dlg.labelText())

    QTimer.singleShot(700, look)
    w.open_project(path)
    timer.stop()
    assert len(w.infos) == 5 and len(ticks) >= 10  # the GUI kept running while reading
    assert seen and seen[0].startswith("Lese Fotos")
    assert "Geöffnet: 5 Fotos" in w.statusBar().currentMessage()

    # cancel: the open project stays
    w.new_project()
    w.undo.setClean()
    before = w.project

    def cancel():
        for d in w.findChildren(QProgressDialog):  # perhaps not shown yet (appears after 0.3 s)
            d.canceled.emit()  # as the "Abbrechen" button does

    QTimer.singleShot(500, cancel)
    w.open_project(path)
    assert w.project is before and not w.project.photos
    assert "abgebrochen" in w.statusBar().currentMessage()


def test_export_from_gui(app, win, photo_dir, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    w = win
    open_and_fill(app, w, photo_dir)
    out = tmp_path / "export.jpg"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
    shown = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: shown.append(a[2]))
    w.export_dialog()
    wait(app, lambda: bool(shown), timeout=60)
    with Image.open(out) as im:
        assert im.size == (3608, 3735)
    assert "3608 × 3735" in shown[0]


def test_folder_watch_updates_pool(app, win, photo_dir):
    from conftest import make_photo

    w = win
    open_and_fill(app, w, photo_dir)
    make_photo(photo_dir / "f_neu.jpg", (2000, 1500))
    (photo_dir / "e_hoch.png").unlink()
    w._check_folder()
    wait(app, layout_ready(w))
    names = sorted(c.path.name for c in w.project.cells)
    assert "e_hoch.png" not in names and "f_neu.jpg" not in names  # new photos go to the pool only
    assert any(p.name == "f_neu.jpg" for p in w.project.photos)
    assert "neues Foto im Fotopool" in w.statusBar().currentMessage()


def test_remove_unused_photos_from_pool(app, win, photo_dir, tmp_path, monkeypatch):
    from conftest import make_photo
    from PySide6.QtWidgets import QMessageBox

    from collagen.core.project import Project

    w = win
    w.open_folder(photo_dir)
    keep = w.project.photos[:2]
    w.add_to_collage(keep)
    wait(app, layout_ready(w))
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    w.remove_unused_dialog()
    assert sorted(w.project.photos) == sorted(keep) and not w.project.excluded
    assert "3 unbenutzte Fotos" in w.statusBar().currentMessage()
    # the watched folder does not bring them back, but new photos still come
    make_photo(photo_dir / "f_neu.jpg", (2000, 1500))
    w._check_folder()
    assert {p.name for p in w.project.photos} == {p.name for p in keep} | {"f_neu.jpg"}
    # saved with the project
    path = tmp_path / "p.collagen"
    w.project.save(path)
    assert len(Project.load(path).dismissed) == 3
    # the same folder opened again: the removed photos come back, unused
    w.add_folder(photo_dir)
    assert len(w.project.photos) == 6 and len(w.project.active_photos()) == 2 and not w.project.dismissed
    assert "3 Fotos aus" in w.statusBar().currentMessage()
    w.add_folder(photo_dir)
    assert "schon im Fotopool" in w.statusBar().currentMessage()
    w.undo.undo()
    assert len(w.project.photos) == 3
    # added again on purpose: back in the pool
    w._import([photo_dir / "a_quer.jpg"], use=False)
    assert photo_dir / "a_quer.jpg" in w.project.photos and photo_dir / "a_quer.jpg" not in w.project.dismissed
    w.undo.undo()
    w.undo.undo()
    w.undo.undo()
    assert len(w.project.photos) == 5


def test_pool_thumb_size_and_large_view(app, win, photo_dir):
    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtGui import QWheelEvent
    from PySide6.QtWidgets import QPushButton

    from collagen.gui.viewer import PhotoViewer

    w = win
    open_and_fill(app, w, photo_dir)
    # size: slider (remembered) and Ctrl+wheel
    w.thumb_size.setValue(260)
    wait(app, lambda: w.pool.thumb == 260)
    assert w.pool.iconSize().width() == 260 and w.settings.value("poolThumb") in (260, "260")
    ev = QWheelEvent(QPointF(10, 10), QPointF(10, 10), QPoint(0, 0), QPoint(0, 120), Qt.MouseButton.NoButton,
                     Qt.KeyboardModifier.ControlModifier, Qt.ScrollPhase.NoScrollPhase, False)
    w.pool.wheelEvent(ev)
    assert w.pool.thumb == 280 and w.thumb_size.value() == 280
    # large view: space on a pool photo, arrows browse, Enter takes it out / in
    wait(app, lambda: w.proxies.pending() == 0)
    first = w.pool.item(0).data(Qt.ItemDataRole.UserRole + 1)
    w.pool.setCurrentRow(0)
    w.pool.setFocus()
    QTest.keyClick(w.pool, Qt.Key.Key_Space)
    v = w._viewer
    assert isinstance(v, PhotoViewer) and v.isVisible() and v.key == first
    assert v.picture.pixmap() is not None and not v.picture.pixmap().isNull()
    assert "in der Collage" in v.info.text() and "1 / 5" == v.counter.text()
    QTest.keyClick(v, Qt.Key.Key_Right)
    second = v.key
    assert second != first and v.counter.text() == "2 / 5"
    QTest.keyClick(v, Qt.Key.Key_Return)  # take it out of the collage
    wait(app, layout_ready(w))
    assert second not in w.project.active_photos() and "nicht in der Collage" in v.info.text()
    # with a photo of the collage selected: put this one in its place
    w.canvas.select(0)
    old = w.project.cells[0].path
    v.refresh()
    assert any("einsetzen" in b.text() for b in v.findChildren(QPushButton))
    QTest.keyClick(v, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert w.project.cells[0].path == second and old not in w.project.active_photos()
    QTest.keyClick(v, Qt.Key.Key_Space)
    assert not v.isVisible()


def test_calendar_remove_unused_this_page_or_all(app, win, calendar_dir, photo_dir, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    w = win
    cal = open_calendar(app, w, calendar_dir, use=False)
    monkeypatch.setattr(w, "_ask_folder_scope", lambda folder: "all")
    w.open_folder(photo_dir)  # shared pool on every page
    w.show_page(1)
    used = w.project.photos[0]
    w.add_to_collage([used])
    wait(app, layout_ready(w))
    pressed = {}

    def fake_exec(box):
        buttons = {b.text(): b for b in box.buttons()}
        pressed["texts"] = list(buttons)
        box._clicked = buttons[next(t for t in buttons if t.startswith(pressed["want"]))]
        return 0

    monkeypatch.setattr(QMessageBox, "exec", fake_exec)
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: box._clicked)
    pressed["want"] = "Nur diese Seite"
    w.remove_unused_dialog()
    assert cal.pages[1].photos == [used]
    assert len(cal.pages[2].photos) > 1  # other pages untouched
    w.show_page(2)
    w.show_page(1)
    assert cal.pages[1].photos == [used]  # the shared pool does not refill this page
    pressed["want"] = "Alle Seiten"
    w.remove_unused_dialog()
    assert all(set(p.photos) == {c.path for c in p.cells} for p in cal.pages)
    assert set(cal.shared) <= {used}
    w._check_folder()
    assert all(set(p.photos) == {c.path for c in p.cells} for p in cal.pages)


def test_drag_from_pool_adds_and_remove_button(app, win, photo_dir):
    w = win
    w.open_folder(photo_dir)
    first, second = w.project.photos[0], w.project.photos[1]
    w.canvas.photosDropped.emit([first, second], -1, False)
    wait(app, layout_ready(w))
    assert sorted(c.path for c in w.project.cells) == sorted([first, second])
    w.canvas.photosDropped.emit([w.project.photos[2]], 0, False)  # onto a photo without Ctrl: add
    wait(app, lambda: len(w.project.cells) == 3 and w._pending_cmd is None)
    w.canvas.removeRequested.emit(0)
    wait(app, lambda: len(w.project.cells) == 2 and w._pending_cmd is None)
    w.pool.removeFromCollage.emit(0)  # dragged back to the pool
    wait(app, lambda: len(w.project.cells) == 1 and w._pending_cmd is None)
    w.clear_btn.click()
    wait(app, lambda: w._pending_cmd is None)
    assert w.project.cells == []


def test_drop_photo_from_pool_replaces(app, win, photo_dir):
    w = win
    open_and_fill(app, w, photo_dir)
    unused = w.project.photos[-1]
    w._toggle_used([unused])
    wait(app, layout_ready(w))
    old = w.project.cells[0].path
    w.canvas.photosDropped.emit([unused], 0, True)  # Ctrl held: replace
    assert w.project.cells[0].path == unused
    assert old in w.project.excluded


def test_profile_change_relayouts(app, win, photo_dir):
    from collagen.core.profiles import Profile

    w = win
    open_and_fill(app, w, photo_dir)
    w.store.save(Profile("Quer 2:1", 400, 200))
    w._fill_profiles()
    w.profile_combo.setCurrentText("Quer 2:1")
    w._on_profile_chosen(w.profile_combo.currentIndex())
    wait(app, layout_ready(w))
    assert w.project.profile.name == "Quer 2:1"
    assert max(c.rect.x + c.rect.w for c in w.project.cells) == pytest.approx(400, abs=0.01)


def test_open_args(app, win, photo_dir):
    from collagen.gui.app import open_args

    files = sorted(photo_dir.glob("*.jpg"))[:2]
    open_args(win, files)
    wait(app, layout_ready(win))
    assert len(win.project.cells) == 2


def test_quality_hints_in_pool(app, win, tmp_path):
    from PIL import ImageFilter

    from test_core import _scene

    d = tmp_path / "Auswahl"
    d.mkdir()
    for i in range(1, 5):
        _scene(i).save(d / f"s{i}.jpg", quality=90)
    _scene(1).crop((10, 10, 1590, 1190)).resize((1600, 1200)).save(d / "s1_kopie.jpg", quality=90)
    _scene(2).filter(ImageFilter.GaussianBlur(6)).save(d / "s2_unscharf.jpg", quality=90)
    w = win
    open_and_fill(app, w, d)
    wait(app, lambda: len(w.ratings) == 6, timeout=60)
    by_name = {p.name: q for p, q in w.ratings.items()}
    assert by_name["s2_unscharf.jpg"].blurry
    assert "auffällig" in w.pool_label.text() and "Serie" in w.pool_label.text()
    texts = [w.pool.item(i).text() for i in range(w.pool.count())]
    assert any("unscharf" in t for t in texts)

    w.collapse_series.setChecked(True)
    hidden = [w.pool.item(i).isHidden() for i in range(w.pool.count())]
    assert sum(hidden) == 2  # copy of s1 and the blurred s2 (a blurred copy is a duplicate too)

    w.drop_flagged()
    wait(app, layout_ready(w))
    w.use_best_of_series()
    wait(app, layout_ready(w))
    assert len(w.project.cells) == 4

    w.order_combo.setCurrentIndex(w.order_combo.findData("quality"))
    w._on_order(0)
    scores = [w.ratings[p].score for p in w.project.photos]
    assert scores == sorted(scores, reverse=True)


def open_calendar(app, w, root, use=True):
    from collagen.core.calendar import build_calendar

    imp = build_calendar(root, "folders", w.project, None, use)
    w._set_calendar(imp.calendar, imp.infos)
    wait(app, lambda: not w._layout_running and w.layout_busy.text() == "")
    return w.calendar


def test_calendar_pages_shared_style_and_undo(app, win, calendar_dir):
    w = win
    cal = open_calendar(app, w, calendar_dir)
    assert w.page_bar.isVisible() and w.g_cal.isVisible()
    assert [len(p.cells) for p in cal.pages[:5]] == [3, 4, 4, 3, 0]
    assert "Deckblatt" in w.windowTitle()

    # switch pages via the page bar
    w.page_bar.pageChosen.emit(2)
    assert w.project is cal.pages[2] and cal.current == 2
    assert "Februar" in w.windowTitle() and "Februar" in w.pool_dock.windowTitle()
    assert len(w.canvas._cells) == 4
    # the photo that is also in January is reported
    assert w.page_warn.isVisible() and "doppelt.jpg" in w.page_warn.text()
    w.chk_dupes.setChecked(False)
    assert not w.page_warn.isVisible() and not cal.check_duplicates
    w.chk_dupes.setChecked(True)

    # a style change applies to every page; other pages are laid out anew when shown
    w.margin.setValue(10.0)
    wait(app, layout_ready(w))
    assert all(p.style.margin_mm == 10.0 for p in cal.pages)
    assert cal.pages[1].needs_relayout()
    w.step_page(-1)
    assert cal.current == 1
    wait(app, lambda: not w._layout_running and not w.project.needs_relayout())
    assert min(c.rect.x for c in w.project.cells) >= 10 - 1e-6

    # layout kind is per page
    w.kind_combo.setCurrentIndex(w.kind_combo.findData("polaroid"))
    w._on_kind(0)
    wait(app, layout_ready(w))
    assert cal.pages[1].layout_kind == "polaroid" and cal.pages[2].layout_kind == "auto"

    # undo on another page jumps back to the page of the change
    w._remove_cell(0)
    wait(app, layout_ready(w))
    assert len(cal.pages[1].cells) == 3
    w.show_page(3)
    w.undo.undo()
    assert w.calendar.current == 1 and len(w.project.cells) == 4

    # photos dragged onto another page are used there too
    w.show_page(3)
    jan_photo = w.calendar.pages[1].photos[0]
    w._photos_to_page([w.project.photos[0]], 4)
    assert len(w.calendar.pages[4].cells) == 1 and w.calendar.current == 3
    assert jan_photo in w.calendar.pages[1].photos


def test_calendar_folder_for_empty_page_save_and_export(app, win, calendar_dir, photo_dir, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    w = win
    cal = open_calendar(app, w, calendar_dir, use=False)
    assert all(not p.cells for p in cal.pages)
    w.show_page(5)
    assert not w.project.photos and w.empty_hint.isVisible() and "Mai" in w.empty_hint.text()
    monkeypatch.setattr(w, "_ask_folder_scope", lambda folder: "page")
    w.open_folder(photo_dir)  # "Nur für Mai": the folder belongs to the current page
    assert w.calendar is cal and cal.pages[5].watch_folder == photo_dir and len(cal.pages[5].photos) == 5
    w.add_all_btn.click()
    wait(app, layout_ready(w))
    assert len(cal.pages[5].cells) == 5

    # a page with photos asks first: cancel keeps everything
    monkeypatch.setattr(w, "_ask_add_or_replace", lambda folder, what: None)
    w.open_folder(calendar_dir / "01_Januar")
    assert cal.pages[5].watch_folder == photo_dir and len(cal.pages[5].photos) == 5

    path = tmp_path / "kalender.collagen"
    w.project_path = path
    assert w.save_project()
    w.open_project(path)
    wait(app, lambda: w.layout_busy.text() == "")
    assert w.calendar is not None and w.calendar.current == 5 and len(w.project.cells) == 5
    assert w.page_bar.isVisible()

    out = tmp_path / "Export"
    out.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(out))
    shown = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: shown.append(a[2]))
    w.export_calendar_dialog()
    wait(app, lambda: bool(shown), timeout=120)
    assert sorted(p.name for p in out.iterdir()) == ["05_Mai.jpg"]
    assert "05_Mai" in shown[0] and "Januar" in shown[0]  # empty pages are listed

    # back to a single collage
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Discard)
    w.new_project()
    assert w.calendar is None and not w.page_bar.isVisible()


def test_new_calendar_dialog(app, win, calendar_dir, monkeypatch):
    from collagen.gui.calendarui import NewCalendarDialog

    dlg = NewCalendarDialog(str(calendar_dir.parent))
    dlg.folder.setText(str(calendar_dir))
    assert "Januar (01_Januar)" in dlg.preview.text() and "März (03 März)" in dlg.preview.text()
    dlg.by_date.setChecked(True)
    assert dlg.mode() == "date" and dlg.year.isEnabled()

    monkeypatch.setattr(NewCalendarDialog, "exec", lambda self: (self.folder.setText(str(calendar_dir)),
                                                                 self.use.setChecked(True), 1)[-1])
    win.new_calendar()
    wait(app, lambda: not win._layout_running and win.layout_busy.text() == "")
    assert win.calendar is not None and len(win.calendar.pages[1].cells) == 4


def test_smart_crop_on_canvas(app, win, photo_dir):
    from collagen.core.render import Crop

    w = win
    open_and_fill(app, w, photo_dir)
    wait(app, lambda: not w._analysis_running)
    # pretend the analysis found a face in the top left corner of every photo
    for p in w.project.photos:
        w.metrics[p].faces = [[0.0, 0.0, 0.08, 0.1, 0.9]]
    w._reassess()
    assert set(w.canvas.faces) == set(w.project.photos)
    crops = [item.crop() for item in w.canvas._cells]
    assert any(c != Crop() for c in crops) and not w.project.crops  # nothing stored, computed on the fly
    moved = next(i for i, c in enumerate(crops) if c != Crop())
    assert crops[moved].cx <= 0.5 and crops[moved].cy <= 0.5

    # a hand-set crop wins, "reset" goes back to the smart crop
    path = w.project.cells[moved].path
    w._on_crop(moved, Crop(1.5, 0.8, 0.8), True, None, False)
    assert w.canvas._cells[moved].crop() == Crop(1.5, 0.8, 0.8)
    w.canvas.select(moved)
    w.reset_crop()
    assert path not in w.project.crops and w.canvas._cells[moved].crop() == crops[moved]

    # switching smart crop off centres the photos again (undoable)
    w.smart_crop.setChecked(False)
    assert all(item.crop() == Crop() for item in w.canvas._cells)
    w.undo.undo()
    c = w.canvas._cells[moved].crop()
    assert w.project.style.smart_crop
    assert (c.cx, c.cy) == pytest.approx((crops[moved].cx, crops[moved].cy), abs=1e-4)


def test_close_asks_about_unused_photos(app, win, photo_dir, tmp_path, monkeypatch):
    from collagen.core.project import Project
    from collagen.gui.mainwindow import MainWindow

    w = win
    w.open_folder(photo_dir)
    keep = w.project.photos[:2]
    w.add_to_collage(keep)
    wait(app, layout_ready(w))
    path = tmp_path / "p.collagen"
    w.project_path = path
    assert w.save_project() and w.undo.isClean()
    asked = []

    def answer(choice):
        monkeypatch.setattr(MainWindow, "_ask_unused_on_close", lambda self, n: asked.append(n) or choice)

    answer("cancel")  # stays open, nothing changed
    assert not w._trim_pool_on_close()
    assert asked == [3] and len(w.project.photos) == 5 and w.undo.isClean()
    answer("keep")
    assert w._trim_pool_on_close() and len(w.project.photos) == 5 and w.undo.isClean()
    answer("remove")  # out of the pool and saved right away, so closing needs no second question
    assert w._trim_pool_on_close()
    assert sorted(w.project.photos) == sorted(keep) and w.undo.isClean()
    loaded = Project.load(path)
    assert len(loaded.photos) == 2 and len(loaded.dismissed) == 3
    asked.clear()
    assert w._trim_pool_on_close() and not asked  # nothing unused: no question
    w.undo.undo()  # Strg+Z brings them back
    assert len(w.project.photos) == 5


def test_autosave_and_recovery(app, win, photo_dir, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox

    from collagen.gui.mainwindow import MainWindow, recovery_path

    w = win
    assert not w.autosave()  # nothing to save yet
    open_and_fill(app, w, photo_dir)
    w._on_swap(0, 1)
    assert w.autosave() and recovery_path().exists()
    assert not w.autosave()  # unchanged since the last autosave
    cells = [c.path for c in w.project.cells]

    # "crash": a new window finds the recovery file
    w2 = MainWindow()
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    assert w2.offer_recovery()
    assert [c.path for c in w2.project.cells] == cells
    assert not w2.undo.isClean() and "•" in w2.windowTitle()
    w2.project_path = tmp_path / "gerettet.collagen"
    assert w2.save_project()
    assert not recovery_path().exists()
    w2.close()

    # declining deletes the copy
    w._on_swap(0, 2)
    assert w.autosave()
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
    w3 = MainWindow()
    assert not w3.offer_recovery() and not recovery_path().exists()
    w3.close()


def test_view_zoom_print_size(app, win, photo_dir):
    w = win
    open_and_fill(app, w, photo_dir)
    c = w.canvas
    assert c.zoom is None and "ganze Seite" in w.status_zoom.text()
    w.canvas.set_zoom(1.0)
    assert c.zoom_percent() == pytest.approx(100, abs=0.5)
    assert "100 %" in w.status_zoom.text()
    # at print size 10 mm on paper are 10 mm on screen
    assert c.transform().m11() == pytest.approx(c.screen_px_per_mm(), rel=1e-3)
    c.zoom_by(2.0)
    assert c.zoom_percent() == pytest.approx(200, abs=1)
    w.canvas.set_zoom(None)
    assert c.zoom is None and c.transform().m11() < c.screen_px_per_mm()
    w.status_zoom.click()
    assert c.zoom == 1.0


def test_polaroid_caption_edit(app, win, photo_dir, monkeypatch):
    from PySide6.QtWidgets import QInputDialog

    w = win
    open_and_fill(app, w, photo_dir)
    w.kind_combo.setCurrentIndex(w.kind_combo.findData("polaroid"))
    w._on_kind(0)
    wait(app, layout_ready(w))
    assert w.project.frame == "polaroid"
    path = w.project.cells[1].path
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Kim, 7 Jahre", True))
    w.edit_caption(1)
    assert w.project.captions[path] == "Kim, 7 Jahre"
    w.canvas.viewport().repaint()  # paints the caption with the handwriting font
    w.undo.undo()
    assert path not in w.project.captions
    w.undo.redo()
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("", True))
    w.edit_caption(1)
    assert path not in w.project.captions


def test_lock_cell_keeps_place_on_reroll(app, win, photo_dir):
    w = win
    open_and_fill(app, w, photo_dir)
    w.canvas.select(2)
    w.toggle_lock_selected()
    path = w.project.cells[2].path
    rect = w.project.cells[2].rect.to_list()
    assert path in w.project.locked
    w.canvas.viewport().repaint()  # padlock badge
    for _ in range(3):
        w.reroll()
        wait(app, layout_ready(w))
        cell = next(c for c in w.project.cells if c.path == path)
        assert cell.rect.to_list() == pytest.approx(rect, abs=1e-3)
    w.kind_combo.setCurrentIndex(w.kind_combo.findData("grid"))
    w._on_kind(0)
    wait(app, layout_ready(w))
    cell = next(c for c in w.project.cells if c.path == path)
    assert cell.rect.to_list() == pytest.approx(rect, abs=1e-3)
    w.unlock_all()
    assert not w.project.locked
    w.undo.undo()
    assert w.project.locked == {path}


def test_swap_mode_by_click(app, win, photo_dir):
    w = win
    open_and_fill(app, w, photo_dir)
    view = w.canvas
    a, b = w.project.cells[0].path, w.project.cells[3].path
    view.set_swap_source(0)
    assert "anklicken" in w.statusBar().currentMessage()
    view.viewport().repaint()  # dashed outline of the source
    item = view._cells[3]
    pos = view.mapFromScene(item.mapToScene(item.rect().center()))
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pos)
    wait(app, lambda: w.project.cells[0].path == b)
    assert w.project.cells[3].path == a and view.swap_source == -1
    # Esc cancels the mode
    view.set_swap_source(1)
    QTest.keyClick(view.viewport(), Qt.Key.Key_Escape)
    assert view.swap_source == -1
    # the ⇄ handle sits next to the × button
    view.select(2)
    c, _r = view._cells[2].swap_button()
    assert view._cells[2]._on_swap_button(c) and not view._cells[2]._on_swap_button(view._cells[2].remove_button()[0])



def test_drag_cell_into_row(app, win, photo_dir):
    """Dragging a cell onto another of its row inserts it there (marker line, undo);
    with Shift it swaps the photos as before."""
    from PySide6.QtCore import QByteArray, QMimeData
    from PySide6.QtGui import QDragMoveEvent, QDropEvent

    from collagen.core.layout import Rect
    from collagen.gui.canvas import MIME_CELL

    w = win
    open_and_fill(app, w, photo_dir)
    view = w.canvas
    prj = w.project
    n = len(prj.cells)
    # one wide photo on top, the others in a row below
    prj.cells[0].rect = Rect(10, 10, 200, 100)
    x = 10.0
    for c in prj.cells[1:]:
        c.rect, c.angle = Rect(x, 113, 40 if c is prj.cells[1] else 30, 60), 0.0
        x += c.rect.w + 3
    view.refresh()
    last = n - 1
    paths = [c.path for c in prj.cells]

    def event(cls, index: int, frac: float, mods=Qt.KeyboardModifier.NoModifier):
        r = prj.cells[index].rect
        pos = view.mapFromScene(QPointF(r.x + r.w * frac, r.y + r.h / 2))
        pos = pos if cls is QDragMoveEvent else QPointF(pos)  # PySide 6.10: QDragMoveEvent will QPoint
        return cls(pos, Qt.DropAction.MoveAction, md, Qt.MouseButton.LeftButton, mods)

    md = QMimeData()  # outlives the events, which do not own it
    md.setData(MIME_CELL, QByteArray(str(last).encode()))

    view.dragMoveEvent(event(QDragMoveEvent, 1, 0.2))
    assert view.drop_line is not None and view.drag_target == -1
    assert view.drop_line.x1() < prj.cells[1].rect.x  # marker left of the first cell
    view.viewport().repaint()
    view.dropEvent(event(QDropEvent, 1, 0.2))
    assert view.drop_line is None
    assert prj.cells[last].rect.x == pytest.approx(10) and prj.cells[1].rect.x == pytest.approx(43)
    assert [c.path for c in prj.cells] == paths  # the photos stay in their cells
    w.undo.undo()
    assert w.project.cells[last].rect.x > 100 and w.project.cells[1].rect.x == pytest.approx(10)
    # Shift: plain swap of the photos
    prj = w.project
    view.dragMoveEvent(event(QDragMoveEvent, 1, 0.2, Qt.KeyboardModifier.ShiftModifier))
    assert view.drop_line is None and view.drag_target == 1
    view.dropEvent(event(QDropEvent, 1, 0.2, Qt.KeyboardModifier.ShiftModifier))
    assert w.project.cells[1].path == paths[last] and w.project.cells[1].rect.x == pytest.approx(10)


def test_many_photos_warning_and_auto_select(app, win, tmp_path, monkeypatch):
    from conftest import make_photo

    import collagen.gui.mainwindow as mw

    d = tmp_path / "Viele"
    d.mkdir()
    for i in range(30):
        make_photo(d / f"f{i:02d}.jpg", (900, 600), ((i * 37) % 255, 90, 150 - i * 3), date=f"2026:07:01 {8 + i // 4:02d}:{i % 4 * 10:02d}:00")
    w = win
    w.open_folder(d)
    asked = []
    monkeypatch.setattr(mw, "confirm_many", lambda *a: asked.append(a[1]) or "cancel")
    w.add_all_btn.click()
    assert asked == [30] and not w.project.active_photos()
    # "Automatisch auswählen": the dialog picks N photos
    monkeypatch.setattr(mw, "confirm_many", lambda *a: "select")
    monkeypatch.setattr(mw.AutoSelectDialog, "exec", lambda self: (self.count.setValue(12), 1)[-1])
    w.add_all_btn.click()
    wait(app, layout_ready(w))
    assert len(w.project.active_photos()) == 12 and len(w.project.cells) == 12
    # replace a cell by a similar photo from the pool
    path = w.project.cells[0].path
    pool = [p for p in w.project.photos if p in w.project.excluded]
    w.replace_cell(0, pool[0])
    assert w.project.cells[0].path == pool[0] and path in w.project.excluded
    w.undo.undo()
    assert w.project.cells[0].path == path
    # "Trotzdem alle"
    monkeypatch.setattr(mw, "confirm_many", lambda *a: "all")
    w.add_all_btn.click()
    wait(app, lambda: len(w.project.cells) == 30 and w._pending_cmd is None and w.layout_busy.text() == "")


def test_calendar_shared_folder_on_all_pages(app, win, calendar_dir, photo_dir, monkeypatch):
    w = win
    cal = open_calendar(app, w, calendar_dir, use=False)
    monkeypatch.setattr(w, "_ask_folder_scope", lambda folder: "all")
    w.open_folder(photo_dir)
    assert cal.shared_folders == [photo_dir] and len(cal.shared) == 5
    for i in (0, 4, 7):
        assert set(cal.shared) <= set(cal.pages[i].photos)
    shared = cal.shared[0]
    w.show_page(4)
    assert w.pool.count() == 5  # the folder is still offered after switching months
    w.add_to_collage([shared])
    wait(app, layout_ready(w))
    w.show_page(7)
    assert shared in w.pool._elsewhere and "Apr" in w.pool._elsewhere[shared]
    assert "auch: Apr" in w.pool._items[shared].text()
    # a new photo in the shared folder appears on every page
    from conftest import make_photo

    make_photo(photo_dir / "neu.jpg", (1600, 1200), (10, 200, 10))
    w._check_folder()
    assert photo_dir / "neu.jpg" in cal.pages[2].photos and photo_dir / "neu.jpg" in w.project.photos
    # removing from the pool removes it everywhere (but not where it is used)
    w._remove_photos([shared])
    assert shared not in cal.shared and shared not in cal.pages[1].photos
    assert shared in cal.pages[4].active_photos()
    w.undo.undo()
    assert shared in w.calendar.shared and shared in w.calendar.pages[1].photos


def test_freeform_move_resize_rotate(app, win, photo_dir):
    w = win
    open_and_fill(app, w, photo_dir)
    view = w.canvas
    w.free_btn.click()
    assert view.freeform and w.act_free.isChecked()
    wait(app, lambda: w.proxies.pending() == 0)
    item = view._cells[1]
    path = item.cell.path
    r0 = item.cell.rect

    def drag(item, local_from, local_to):
        a = view.mapFromScene(item.mapToScene(local_from))
        b = view.mapFromScene(item.mapToScene(local_to))
        QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, a)
        for k in range(1, 6):
            QTest.mouseMove(view.viewport(), a + (b - a) * k / 5)
        QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, b)

    # move: drag the body by 10 mm to the right (or left if at the edge)
    c = item.rect().center()
    dx = 10.0 if r0.x + r0.w + 12 < w.project.profile.width_mm else -10.0
    drag(item, c, c + QPointF(dx, 0))
    item = view._cells[1]
    assert item.cell.rect.x == pytest.approx(r0.x + dx, abs=1.0) and path in w.project.locked
    assert w.project.layout_label == "Eigene Anordnung"
    w.undo.undo()
    assert w.project.cells[1].rect.x == pytest.approx(r0.x, abs=1e-6) and path not in w.project.locked
    w.undo.redo()
    # resize from the bottom-right corner (keeps proportions)
    item = view._cells[1]
    view.select(1)
    r1 = item.cell.rect
    handles, _r = item.free_handles()
    drag(item, handles["br"], handles["br"] - QPointF(r1.w * 0.3, r1.h * 0.3))
    r2 = w.project.cells[1].rect
    assert r2.w == pytest.approx(r1.w * 0.7, rel=0.08) and r2.aspect == pytest.approx(r1.aspect, rel=0.02)
    assert r2.x == pytest.approx(r1.x, abs=0.5) and r2.y == pytest.approx(r1.y, abs=0.5)
    # rotate with the handle above the photo
    item = view._cells[1]
    handles, _r = item.free_handles()
    cen = item.rect().center()
    drag(item, handles["rot"], cen + QPointF(40, -40))
    assert w.project.cells[1].angle == pytest.approx(45, abs=3)
    # the edited photo keeps its place when the others are arranged anew
    rect = w.project.cells[1].rect.to_list()
    w.reroll()
    wait(app, layout_ready(w))
    cell = next(c for c in w.project.cells if c.path == path)
    assert cell.rect.to_list() == pytest.approx(rect, abs=1e-3)
    # front / back
    idx = next(i for i, c in enumerate(w.project.cells) if c.path == path)
    w.restack(idx, False)
    assert w.project.cells[0].path == path and view.selected == 0
    w.free_btn.click()
    assert not view.freeform


def test_theme_deco_proof_and_custom_shape(app, win, photo_dir, tmp_path, monkeypatch):
    from PySide6.QtGui import QPalette
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    w = win
    open_and_fill(app, w, photo_dir)
    # design switch
    w.set_theme("dark")
    assert app.palette().color(QPalette.ColorRole.Window).lightness() < 128
    assert w.settings.value("theme") == "dark"
    w.set_theme("light")
    assert app.palette().color(QPalette.ColorRole.Window).lightness() > 128
    w.set_theme("system")

    # deco
    w.deco_combo.setCurrentIndex(w.deco_combo.findData("tape"))
    w._on_deco()
    assert w.project.style.deco == "tape"
    assert w.canvas._cells[0].boundingRect().top() < w.canvas._cells[0].rect().top() - 10
    w.canvas.viewport().repaint()
    w.undo.undo()
    assert w.project.style.deco == "none"

    # test print around the selected photo
    out = tmp_path / "probe.pdf"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), "PDF (*.pdf)"))
    shown = []
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: shown.append(a[2]))
    w.canvas.select(0)
    w.proof_dialog()
    wait(app, lambda: bool(shown), timeout=120)
    assert out.read_bytes().startswith(b"%PDF") and "100 %" in shown[0]

    # custom shape from a PNG
    from PIL import ImageDraw

    png = tmp_path / "wolke.png"
    im = Image.new("RGBA", (300, 200), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse([0, 20, 300, 200], fill=(0, 0, 0, 255))
    im.save(png)
    w.kind_combo.setCurrentIndex(w.kind_combo.findData("shape"))
    w._on_kind(0)
    wait(app, layout_ready(w))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(png), ""))
    w.shape_combo.setCurrentIndex(w.shape_combo.findData("custom"))
    w._on_shape_chosen(0)
    wait(app, layout_ready(w))
    assert w.project.shape_spec.name == "custom" and w.project.shape_spec.path == str(png)
    assert "wolke" in w.shape_combo.currentText()
    # cancelling the file dialog keeps the shape
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: ("", ""))
    w._on_shape_chosen(0)
    assert w.project.shape_spec.path == str(png)


def test_new_calendar_dialog_picks_shared_pool(app, win, photo_dir):
    from collagen.gui.calendarui import NewCalendarDialog

    dlg = NewCalendarDialog(str(photo_dir.parent))
    dlg.folder.setText(str(photo_dir))  # no month folders -> shared pool
    assert dlg.by_shared.isChecked() and dlg.mode() == "shared" and "jeder Seite" in dlg.preview.text()


def test_add_second_folder_keeps_collage(app, win, photo_dir, calendar_dir, monkeypatch):
    w = win
    open_and_fill(app, w, photo_dir)
    cells = [(c.path, c.rect.to_list()) for c in w.project.cells]
    second = calendar_dir / "01_Januar"
    # opening another folder asks; "Hinzufügen" keeps the collage and mixes the folders
    monkeypatch.setattr(w, "_ask_add_or_replace", lambda folder, what: "add")
    w.open_folder(second)
    assert [(c.path, c.rect.to_list()) for c in w.project.cells] == cells
    assert len(w.project.photos) == 5 + 4 and w.project.folders() == [photo_dir, second]
    assert w.pool.count() == 9 and len(w._watcher.directories()) == 2
    # photos from both folders in one collage
    jan = [p for p in w.project.photos if p.parent == second]
    w.add_to_collage(jan[:2])
    wait(app, layout_ready(w))
    assert {c.path.parent for c in w.project.cells} == {photo_dir, second}
    # both folders are watched: a new photo in the second one appears in the pool
    from conftest import make_photo

    make_photo(second / "neu.jpg", (1600, 1200), (10, 200, 10))
    w._check_folder()
    assert second / "neu.jpg" in w.project.photos
    # saved and reopened, both folders stay
    from collagen.core.project import Project

    back = Project.from_dict(w.project.to_dict(photo_dir.parent), base=photo_dir.parent)
    assert back.folders() == [photo_dir, second]
    # dropping a third folder onto the window also only fills the pool
    third = calendar_dir / "Februar"
    n_cells = len(w.project.cells)
    w._on_files_dropped([third], -1)
    assert len(w.project.cells) == n_cells and third in w.project.folders()
    # "Neu beginnen" starts a fresh collage with the new folder only
    monkeypatch.setattr(w, "_ask_add_or_replace", lambda folder, what: "replace")
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Discard)
    w.open_folder(second)
    assert not w.project.cells and w.project.folders() == [second]


def test_calendar_page_add_folder_and_second_shared_folder(app, win, calendar_dir, photo_dir, monkeypatch):
    w = win
    cal = open_calendar(app, w, calendar_dir)
    cells = [c.path for c in cal.pages[1].cells]
    w.show_page(1)
    monkeypatch.setattr(w, "_ask_folder_scope", lambda folder: "page")
    monkeypatch.setattr(w, "_ask_add_or_replace", lambda folder, what: "add")
    w.open_folder(photo_dir)
    assert [c.path for c in w.project.cells] == cells and len(w.project.photos) == 4 + 5
    # shared folders add up instead of replacing each other
    monkeypatch.setattr(w, "_ask_folder_scope", lambda folder: "all")
    w.open_folder(calendar_dir / "Februar")
    w.open_folder(calendar_dir / "03 März")
    assert cal.shared_folders == [calendar_dir / "Februar", calendar_dir / "03 März"]
    assert len(cal.shared) == 4 + 3 and set(cal.shared) <= set(cal.pages[7].photos)
    assert [c.path for c in w.project.cells] == cells


def test_corrections_templates_and_colors(app, win, photo_dir, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QInputDialog, QMessageBox

    from collagen.core.adjust import Adjust

    w = win
    open_and_fill(app, w, photo_dir)
    wait(app, lambda: w.proxies.pending() == 0)
    # uniform filter for all photos
    p = w.adjust_panel
    p.filter.setCurrentIndex(p.filter.findData("sepia"))
    p.filter.activated.emit(p.filter.currentIndex())
    assert w.project.style.adjust.filter == "sepia"
    p.sliders["warmth"].setValue(30)
    assert w.project.style.adjust == Adjust(warmth=30, filter="sepia")
    w.canvas.viewport().repaint()  # adjusted proxies
    w._refresh_suggestion_thumbs()
    w.undo.undo()
    assert w.project.style.adjust == Adjust(filter="sepia") and p.sliders["warmth"].value() == 0
    p.reset.click()
    assert w.project.style.adjust.neutral
    # one photo
    from collagen.gui import adjustui

    path = w.project.cells[0].path
    monkeypatch.setattr(adjustui.PhotoAdjustDialog, "exec",
                        lambda self: (self.panel.sliders["brightness"].setValue(40), self._preview(), 1)[-1])
    w.adjust_photo(0)
    assert w.project.adjusts[path] == Adjust(brightness=40)
    assert w.project.adjust_for(path) == Adjust(brightness=40)
    w.undo.undo()
    assert path not in w.project.adjusts

    # style templates
    n = w.style_combo.count()
    w.style_combo.setCurrentIndex(w.style_combo.findData("Vintage-Album"))
    w.apply_style_template("Vintage-Album")
    wait(app, layout_ready(w))
    assert w.project.style.deco == "tape" and w.project.style.adjust.filter == "vintage"
    assert w.adjust_panel.filter.currentData() == "vintage" and w.deco_combo.currentData() == "tape"
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: ("Mein Urlaub", True))
    w.save_style_template()
    assert w.style_combo.count() == n + 2 and w.style_combo.currentData() == "Mein Urlaub"  # separator + entry
    assert w.style_del_btn.isEnabled()
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    w.delete_style_template()
    assert w.style_combo.count() == n
    w.undo.undo()
    wait(app, layout_ready(w))
    assert w.project.style.deco == "none"

    # colours from the photos
    sug = w.color_suggestions()
    assert sug["background"] and len(sug["gradient"]) == 2
    w.apply_colors("background", [sug["background"][0]])
    assert w.project.style.background.kind == "color" and w.project.style.background.color == sug["background"][0]
    w.apply_colors("gradient", sug["gradient"])
    assert w.project.style.background.kind == "gradient"
    w.apply_colors("frame", ["#123456"])
    wait(app, layout_ready(w))
    assert w.project.style.border_color == "#123456" and w.project.style.border_mm > 0


def test_calendar_template_and_season_colors(app, win, calendar_dir):
    w = win
    cal = open_calendar(app, w, calendar_dir)
    w.show_page(3)
    w.apply_style_template("Winter")
    wait(app, lambda: not w._layout_running and w.layout_busy.text() == "" and w._pending_cmd is None)
    assert all(p.style.adjust.filter == "cool" for p in cal.pages)  # the whole calendar
    sug = w.color_suggestions()
    assert sug["season"][0].startswith("#")


def test_trim_photo(app, win, photo_dir, monkeypatch):
    """Zuschneiden: the frame keeps the cell's shape (the collage stays) or is
    free (the collage is arranged anew); undo brings the whole photo back."""
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QImage

    from collagen.gui.trimdialog import TrimDialog

    # the dialog: a locked shape stays locked, free frames can be drawn
    img = QImage(400, 300, QImage.Format.Format_RGB888)
    img.fill(Qt.GlobalColor.white)
    d = TrimDialog(img, (4000, 3000), (0.25, 0.0, 0.75, 1.0), 0.5, "x.jpg", keep=True)
    r = d.view.rect_px
    assert r.width() / r.height() == pytest.approx(0.5) and r.height() == pytest.approx(3000)
    d.view.set_rect(QRectF(0, 0, 3000, 800))  # any shape asked for: still 1 : 2
    assert d.view.rect_px.width() / d.view.rect_px.height() == pytest.approx(0.5)
    d.keep.setChecked(False)
    d.view.whole()
    assert d.trim() is None
    d.show()
    app.processEvents()

    def screen(x, y):
        return d.view.to_screen(QRectF(x, y, 0, 0)).topLeft().toPoint()

    # the frame is the whole photo: dragging inside draws a new one
    QTest.mousePress(d.view, Qt.MouseButton.LeftButton, pos=screen(1000, 1000))
    QTest.mouseMove(d.view, screen(2000, 2500))
    QTest.mouseRelease(d.view, Qt.MouseButton.LeftButton, pos=screen(2000, 2500))
    x0, y0, x1, y1 = d.trim()
    assert (x0, y0, x1, y1) == (pytest.approx(0.25, abs=0.01), pytest.approx(1 / 3, abs=0.01),
                                pytest.approx(0.5, abs=0.01), pytest.approx(5 / 6, abs=0.01))
    # drag the frame: it moves, keeps its size and stays inside the photo
    QTest.mousePress(d.view, Qt.MouseButton.LeftButton, pos=screen(1500, 2000))
    QTest.mouseMove(d.view, screen(3900, 2900))
    QTest.mouseRelease(d.view, Qt.MouseButton.LeftButton, pos=screen(3900, 2900))
    r = d.view.rect_px
    assert r.right() == pytest.approx(4000) and r.bottom() == pytest.approx(3000)
    assert r.width() == pytest.approx(1000, abs=15) and r.height() == pytest.approx(1500, abs=15)
    d.close()

    w = win
    open_and_fill(app, w, photo_dir)
    wait(app, lambda: w.proxies.pending() == 0)
    path = w.project.cells[0].path
    rects = [c.rect for c in w.project.cells]
    undo_before = w.undo.count()

    def run(rect, keep):
        def exec_(dlg):
            dlg.keep.setChecked(keep)
            dlg.view.set_rect(rect(dlg))
            return 1
        monkeypatch.setattr(TrimDialog, "exec", exec_)
        w.trim_photo(0)

    # keeping the cell's shape: a smaller section, the collage stays as it is
    run(lambda dlg: QRectF(dlg.view.rect_px.x(), dlg.view.rect_px.y(),
                           dlg.view.rect_px.width() / 2, dlg.view.rect_px.height() / 2), True)
    assert path in w.project.trims and w.undo.count() == undo_before + 1
    assert [c.rect for c in w.project.cells] == rects
    info = w.project.trimmed(w.infos[path])
    from collagen.core.layout import photo_area

    assert info.aspect == pytest.approx(photo_area(rects[0], w.project.style.border_mm, w.project.frame).aspect,
                                        rel=0.01)
    w.undo.undo()
    assert w.project.trims == {}

    # free: a narrow strip, the collage is arranged anew around it
    w.canvas.select(0)
    run(lambda dlg: QRectF(0, 0, dlg.pw * 0.3, dlg.ph), False)
    wait(app, layout_ready(w))
    assert w.project.trims[path] == (0.0, 0.0, pytest.approx(0.3, abs=1e-4), 1.0)
    assert w.undo.undoText() == "Zuschneiden"
    assert str(w.settings.value("trimKeepAspect")) == "false"  # remembered
    w.undo.undo()
    wait(app, lambda: w._pending_cmd is None)
    assert w.project.trims == {}


def test_replace_by_similar_photo_dialog(app, win, photo_dir, monkeypatch):
    """"Ersetzen durch ähnliches Foto": the candidates in a dialog, large enough to
    tell them apart; Enter puts the chosen one into the cell."""
    from collagen.gui.similardialog import SimilarDialog

    w = win
    open_and_fill(app, w, photo_dir)
    wait(app, lambda: w.proxies.pending() == 0)
    current = w.project.cells[0].path
    w._toggle_used([w.project.cells[1].path])  # back to the pool
    wait(app, layout_ready(w))
    others = [p for p in w.project.photos if p in w.project.excluded]
    assert others
    dlg = SimilarDialog(current, others, w.proxies, w._photo_label, w, size=200)
    assert dlg.grid.iconSize().width() == 200 and dlg.grid.count() == len(others)
    assert not dlg.grid.item(0).icon().isNull()
    dlg.set_size(320)
    assert dlg.grid.iconSize().width() == 320 and dlg.size.value() == 320
    dlg.show()
    dlg.grid.setCurrentRow(0)
    QTest.keyClick(dlg.grid, Qt.Key.Key_Return)
    assert dlg.result() == 1 and dlg.chosen == others[0]

    # from the main window: the chosen photo replaces the one in the cell
    index = next(i for i, c in enumerate(w.project.cells) if c.path == current)

    def exec_(d):
        d.chosen = others[0]
        return 1
    monkeypatch.setattr(SimilarDialog, "exec", exec_)
    w.choose_similar(index, others)
    assert w.project.cells[index].path == others[0]
    assert current in w.project.excluded


def test_archive_browser_best_photos_into_pool(app, win, tmp_path, monkeypatch):
    """Photos analysed on the NAS: the window lists folders and the best photos,
    which go into the pool; previews come from the archive."""
    from conftest import make_photo

    from collagen.core import archive as arc
    from collagen.core.archive import ArchiveAnalyzer

    monkeypatch.setenv("COLLAGEN_MODELLE", str(tmp_path / "keine-modelle"))  # no real AI: plain colours are "junk"
    arc.forget_archives()
    root = tmp_path / "Fotos"
    for folder, n in (("2026/26-01-11 SchneeHerzoBase", 7), ("2026/26-07-02 Ostsee", 4)):
        d = root / folder
        d.mkdir(parents=True)
        for i in range(n):
            make_photo(d / f"IMG_{i}.jpg", (1600, 1200), (30 * i, 100, 200 - 20 * i), date=f"2026:01:11 1{i}:00:00")
    an = ArchiveAnalyzer(root, ["2026"], workers=2, log=lambda _m: None)
    an.run()
    an.close()

    folder = root / "2026" / "26-01-11 SchneeHerzoBase"
    win.open_folder(folder)
    w = win
    wait(app, lambda: len(w.ratings) == 7)
    # the archive is found from the opened folder, no question asked
    monkeypatch.setattr(w, "_ask_archive_root", lambda: pytest.fail("should find the archive"))
    w.archive_browser()
    b = w._archive_panel
    wait(app, lambda: b.isVisible())
    # a tab of the left side bar, not a window of its own
    assert w.photo_tabs.currentWidget() is w.archive_tab and b.window() is w
    assert "11 Fotos in 2 Ordnern" in b.state.text()
    # newest folder first
    assert b.current_folder() == "2026/26-07-02 Ostsee"
    year = b.tree.topLevelItem(0)
    assert year.text(0) == "2026" and year.text(1) == "11"
    assert [year.child(i).text(0) for i in range(year.childCount())] == ["Juli", "Januar"]  # newest first
    jan = b.tree.findItems("SchneeHerzoBase", Qt.MatchFlag.MatchContains | Qt.MatchFlag.MatchRecursive)[0]
    b.tree.setCurrentItem(jan)
    b.count.setValue(3)
    assert b.grid.count() == 3
    assert b.summary.text() == "Zeigt die besten 3 von 7 Fotos."
    # "alle": one step above the largest number, or typed in
    b.count.setValue(b.count.maximum())
    assert b.count.text() == "alle" and b.count.limit() is None
    assert b.grid.count() == 7 and b.summary.text() == "Zeigt alle 7 Fotos." and b.filter_info.text() == "alle"
    assert int(w.settings.value("archiveCount")) == b.count.maximum()  # remembered
    b.count.lineEdit().selectAll()
    QTest.keyClicks(b.count, "5")
    b.count.interpretText()
    assert b.count.value() == 5 and b.grid.count() == 5
    b.count.lineEdit().selectAll()
    QTest.keyClicks(b.count, "alle")
    b.count.interpretText()
    assert b.count.limit() is None and b.grid.count() == 7
    b.count.setValue(3)
    # face filter: the synthetic photos have no faces
    assert b.faces.itemText(2) == "ohne Gesichter (7)"
    b.faces.setCurrentIndex(1)
    assert b.grid.count() == 0 and b.summary.text().startswith("Keine Fotos passen")
    b.faces.setCurrentIndex(0)
    # only portrait / only landscape (all synthetic photos are landscape)
    b.shape.setCurrentIndex(1)
    assert b.grid.count() == 0
    b.shape.setCurrentIndex(2)
    assert b.grid.count() == 3
    b.shape.setCurrentIndex(0)
    # a month or the whole year: ranked across all its folders
    b.tree.setCurrentItem(year)
    assert b.current_folder() is None and not b.open_btn.isEnabled()
    assert {e.rel.split("/")[1] for e in b._entries} == {"26-01-11 SchneeHerzoBase", "26-07-02 Ostsee"}
    b.tree.setCurrentItem(jan)
    wait(app, lambda: not b._pending)
    assert all(e.rel in b._thumbs for e in b._entries)
    b.filter.setText("ostsee")
    assert jan.isHidden()
    b.filter.setText("")
    # words count across year, month and folder; case, accents and "ß" do not matter
    ostsee = b.tree.findItems("Ostsee", Qt.MatchFlag.MatchContains | Qt.MatchFlag.MatchRecursive)[0]
    january = jan.parent()
    assert january.text(0) == "Januar"
    b.tree.setCurrentItem(ostsee)
    january.setExpanded(False)
    b.filter.setText("Juli 2026")
    assert not ostsee.isHidden() and jan.isHidden()
    b.filter.setText("2026 OSTSÉE")
    assert not ostsee.isHidden() and jan.isHidden()
    b.filter.setText("januar ostsee")
    assert ostsee.isHidden() and jan.isHidden()
    b.filter.setText("Schnée Januar")
    assert not jan.isHidden()
    assert ostsee.isHidden() and january.isExpanded()
    # cleared: everything is shown again and the tree folds back
    b.filter.setText("")
    assert not jan.isHidden() and not ostsee.isHidden()
    assert not january.isExpanded() and year.isExpanded() and ostsee.parent().isExpanded()
    b.tree.setCurrentItem(jan)

    # large view: space, the NAS preview (1600 px), Enter into the pool
    from collagen.gui.viewer import PhotoViewer

    b.grid.setCurrentRow(0)
    b.grid.item(0).setSelected(True)
    b.show_preview()
    v = b._viewer
    assert isinstance(v, PhotoViewer) and v.key == b._entries[0].rel
    wait(app, lambda: v.key in b._big)
    assert max(b._big[v.key].width(), b._big[v.key].height()) > 220
    assert "KI-Note" in v.info.text() or "Bewertung" in v.info.text()
    QTest.keyClick(v, Qt.Key.Key_Right)
    assert v.index == 1
    added = []
    b.addRequested.connect(added.append)
    QTest.keyClick(v, Qt.Key.Key_Return)
    assert added == [[root / b._entries[1].rel]]
    b.addRequested.disconnect(added.append)
    v.close()
    b.grid.clearSelection()

    # favourite: always first
    last_rel = b._entries[-1].rel
    b.grid.item(2).setSelected(True)
    b._mark(1)
    assert b._entries[0].rel == last_rel and b.grid.item(0).text().startswith("★")

    # into the pool of a fresh project
    w.undo.setClean()  # the large view put a photo into the pool
    w.new_project()
    w.undo.setClean()
    b.grid.clearSelection()
    b.grid.item(0).setSelected(True)
    b.grid.item(1).setSelected(True)
    b.add_btn.click()
    assert len(w.project.photos) == 2
    assert root / last_rel in w.project.photos

    # previews for the canvas come from the NAS preview, not from the original
    from collagen.gui import proxies

    monkeypatch.setattr(proxies, "load_proxy", lambda *_a, **_k: pytest.fail("original decoded"))
    img = proxies.build_proxy(folder / "IMG_4.jpg", 320)
    assert max(img.size) == 320
    # Strg+B again: back to the pool, and once more to the best photos
    w.archive_browser()
    assert w.photo_tabs.currentWidget() is w.pool_tab and not b.isVisible()
    w.archive_browser()
    assert w._archive_panel is b and b.isVisible()
    b.shutdown()
    arc.forget_archives()


def test_archive_panel_side_bar(app, win, tmp_path, monkeypatch):
    """The best photos sit in the left side bar: the tree folds away, the filters
    too, keys only count in the grid, used photos are marked, and photos dragged
    from there go straight into the collage."""
    from conftest import make_photo

    from collagen.core import archive as arc
    from collagen.core.archive import ArchiveAnalyzer

    monkeypatch.setenv("COLLAGEN_MODELLE", str(tmp_path / "keine-modelle"))
    arc.forget_archives()
    root = tmp_path / "Fotos"
    d = root / "2026" / "26-03-01 Radtour"
    d.mkdir(parents=True)
    for i in range(5):
        make_photo(d / f"IMG_{i}.jpg", (1600, 1200), (40 * i, 120, 200 - 30 * i), date=f"2026:03:01 1{i}:00:00")
    an = ArchiveAnalyzer(root, ["2026"], workers=2, log=lambda _m: None)
    an.run()
    an.close()
    w = win
    monkeypatch.setattr(w, "_archive_root", lambda: root)
    # opening the tab by hand opens the archive known already
    w.photo_tabs.setCurrentWidget(w.archive_tab)
    b = w._archive_panel
    assert b is not None and b.isVisible() and not w.archive_hint.isVisible()
    assert "Radtour" in b.scope_btn.text()

    # the tree folds away when a folder is chosen; the button brings it back
    assert b.tree_box.isVisible()
    b.fold_tree()
    assert not b.tree_box.isVisible() and not b.scope_btn.isChecked() and b.scope_btn.text().startswith("▸")
    b.scope_btn.click()
    assert b.tree_box.isVisible() and b.scope_btn.text().startswith("▾")
    folder = b.tree.findItems("Radtour", Qt.MatchFlag.MatchContains | Qt.MatchFlag.MatchRecursive)[0]
    b.tree.setCurrentItem(folder)
    b.tree.setFocus()
    QTest.keyClick(b.tree, Qt.Key.Key_Return)
    assert not b.tree_box.isVisible()

    # filters: folded, one line says what is in effect
    assert not b.filter_box.isVisible() and b.filter_info.text() == f"beste {b.count.value()}"
    b.filter_btn.click()
    assert b.filter_box.isVisible()
    b.shape.setCurrentIndex(2)
    assert "Querformat" in b.filter_info.text()
    b.shape.setCurrentIndex(0)
    b.filter_btn.click()

    # preview size: slider and Ctrl+wheel, remembered
    b.thumb_size.setValue(200)
    assert b.grid.thumb == 200 and b.grid.item(0).sizeHint().width() == 212
    assert int(w.settings.value("archiveThumb")) == 200

    # F in the grid: favourite – not "Freiform" of the collage
    open_and_fill(app, w, d)
    w.archive_browser()  # back to the pool …
    w.archive_browser()  # … and to the best photos
    assert w.photo_tabs.currentWidget() is w.archive_tab
    b.grid.setFocus()
    b.grid.setCurrentRow(0)
    b.grid.item(0).setSelected(True)
    rel = b._entries[0].rel
    QTest.keyClick(b.grid, Qt.Key.Key_F)
    assert not w.canvas.freeform
    assert b.archive.favourites().get(rel, 0) > 0
    QTest.keyClick(b.grid, Qt.Key.Key_F)
    assert b.archive.favourites().get(rel, 0) == 0

    # photos in the collage are marked
    used = {p.relative_to(root).as_posix() for p in w.project.active_photos()}
    assert used and all(b._items[r].text().startswith("✓") for r in used if r in b._items)

    # dragging from the grid gives the files; dropped on the collage they are used
    item = b.grid.item(0)
    md = b.grid.mimeData([item])
    assert [Path(u.toLocalFile()) for u in md.urls()] == [root / item.data(Qt.ItemDataRole.UserRole)]

    # the settings bar on the right can go away (F9) for room
    assert w.settings_dock.isVisible()
    w.settings_dock.toggleViewAction().trigger()
    assert not w.settings_dock.isVisible()
    w.settings_dock.toggleViewAction().trigger()
    assert w.settings_dock.isVisible()
    arc.forget_archives()


def test_archive_browser_search(app, tmp_path, monkeypatch):
    """Free-text search: asks for the model once, then finds by what is on the photo,
    most relevant first, combined with the other filters."""
    import numpy as np
    from conftest import make_photo
    from test_archive import FakeRater

    from collagen.core import ai, search
    from collagen.core import archive as arc
    from collagen.core.archive import ArchiveAnalyzer, open_archive
    from collagen.gui.archiveui import ArchivePanel

    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("COLLAGEN_MODELLE", str(tmp_path / "modelle"))
    arc.forget_archives()
    root = tmp_path / "Fotos"
    d = root / "2026" / "26-10-03 Herbst"
    d.mkdir(parents=True)
    colours = [(200, 40, 40), (40, 200, 40), (40, 40, 200), (190, 60, 50), (120, 120, 120)]
    for i, c in enumerate(colours):
        make_photo(d / f"IMG_{i}.jpg", (1600, 1200), c, date=f"2026:10:03 1{i}:00:00")
    monkeypatch.setattr(ai, "available", lambda: True)
    monkeypatch.setattr(ai, "get_rater", lambda: FakeRater())
    an = ArchiveAnalyzer(root, ["2026"], workers=2, log=lambda _m: None)
    an.run()
    an.close()
    arch = open_archive(root)
    emb = arch.embeddings(["2026/26-10-03 Herbst"])

    class Encoder:
        """'rot' points like the red photo; the neutral text like the grey one."""
        neutral = emb["2026/26-10-03 Herbst/IMG_4.jpg"]

        def query(self, text):
            return emb["2026/26-10-03 Herbst/IMG_0.jpg"] if "rot" in text else emb["2026/26-10-03 Herbst/IMG_2.jpg"]

    ready = {"ok": False}
    monkeypatch.setattr(search, "missing_packages", lambda: [])
    monkeypatch.setattr(search, "model_ready", lambda folder=None: ready["ok"])
    monkeypatch.setattr(search, "get_encoder", lambda: Encoder())

    def fake_download(progress=None, cancelled=None):
        progress(50, 100)
        progress(100, 100)
        ready["ok"] = True

    monkeypatch.setattr(search, "download", fake_download)

    b = ArchivePanel(arch)
    b.show()
    wait(app, lambda: b.isVisible())
    assert b.grid.count() == 5
    b.search.setText("rote Blätter")
    b.search.returnPressed.emit()
    assert b.grid.count() == 0 and "Suchmodell laden" in b.summary.text()
    assert b.search_dl.isVisibleTo(b)
    b.search_dl.click()
    wait(app, lambda: b._download is None and b.grid.count() > 0)
    assert not b.search_dl.isVisibleTo(b)
    rels = [e.rel.rsplit("/", 1)[1] for e in b._entries]
    assert rels[0] == "IMG_0.jpg" and "IMG_3.jpg" in rels  # the red and the reddish one
    assert "IMG_2.jpg" not in rels and "IMG_4.jpg" not in rels
    assert "Treffer zu „rote Blätter“" in b.summary.text()
    assert "Passt zur Suche: sehr gut" in b.grid.item(0).toolTip()
    # stricter: the reddish one may drop out, never the red one
    b.strict.setCurrentIndex(b.strict.findData("eng"))
    assert b._entries and b._entries[0].rel.endswith("IMG_0.jpg")
    # combined with other filters: hidden photos stay hidden
    arch.set_favourite(b._entries[0].rel, -1)
    b._fill()
    assert all(not e.rel.endswith("IMG_0.jpg") for e in b._entries)
    # clearing the search shows the best photos again
    b.search.clear()
    b.search.returnPressed.emit()
    assert b.grid.count() == 4 and "Treffer" not in b.summary.text()

    # an archive from an older NAS version: no embeddings, the window says what to do
    monkeypatch.setattr(arch, "embeddings", lambda folders: {})
    monkeypatch.setattr(arch, "has_embeddings", lambda: False)
    b.reload()
    b.search.setText("rot")
    b.search.returnPressed.emit()
    assert b.grid.count() == 0 and "Neu bereitstellen" in b.summary.text()
    b.close()
    arc.forget_archives()


def test_archive_browser_find_similar(app, tmp_path, monkeypatch):
    """'Ähnliche suchen': the selected photos are the examples, no language model
    needed; the search stays when another scope is chosen."""
    from conftest import make_photo
    from test_archive import FakeRater

    from collagen.core import ai, search
    from collagen.core import archive as arc
    from collagen.core.archive import ArchiveAnalyzer, open_archive
    from collagen.gui.archiveui import ArchivePanel

    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("COLLAGEN_MODELLE", str(tmp_path / "modelle"))
    arc.forget_archives()
    root = tmp_path / "Fotos"
    colours = {"26-05-01 Treffen": [(200, 40, 40), (40, 200, 40), (40, 40, 200)],
               "26-06-12 Ausflug": [(190, 50, 45), (30, 160, 60), (60, 60, 210)]}
    for folder, cs in colours.items():
        d = root / "2026" / folder
        d.mkdir(parents=True)
        for i, c in enumerate(cs):
            make_photo(d / f"IMG_{i}.jpg", (1600, 1200), c, date=f"2026:0{folder[4]}:0{i + 1} 12:00:00")
    monkeypatch.setattr(ai, "available", lambda: True)
    monkeypatch.setattr(ai, "get_rater", lambda: FakeRater())
    an = ArchiveAnalyzer(root, ["2026"], workers=2, log=lambda _m: None)
    an.run()
    an.close()
    monkeypatch.setattr(search, "get_encoder", lambda: pytest.fail("no language model for examples"))
    monkeypatch.setattr(search, "model_ready", lambda folder=None: False)

    b = ArchivePanel(open_archive(root))
    b.show()
    wait(app, lambda: b.isVisible())
    may = b.tree.findItems("Treffen", Qt.MatchFlag.MatchContains | Qt.MatchFlag.MatchRecursive)[0]
    b.tree.setCurrentItem(may)
    assert not b.similar_btn.isEnabled()
    red = "2026/26-05-01 Treffen/IMG_0.jpg"
    b._items[red].setSelected(True)
    assert b.similar_btn.isEnabled()
    b.similar_btn.click()
    assert [e.rel for e in b._entries] == [red]  # only the red photo in this folder
    assert b.example_label.isVisibleTo(b) and "IMG_0.jpg" in b.example_label.text()
    assert "Treffer ähnlich wie IMG_0.jpg" in b.summary.text()
    assert "Beispielfoto" in b.grid.item(0).toolTip()
    # the whole year: the reddish photo of June is found as well
    b.tree.setCurrentItem(b.tree.topLevelItem(0))
    assert [e.rel for e in b._entries] == [red, "2026/26-06-12 Ausflug/IMG_0.jpg"]
    # ending it shows the best photos again
    b.example_clear.click()
    assert not b.example_label.isVisibleTo(b) and len(b._entries) == 6
    b.close()
    arc.forget_archives()


def test_archive_browser_search_by_place(app, tmp_path, monkeypatch):
    """A place name in the search finds the photos taken there (GPS), no language model needed."""
    from conftest import make_photo

    from collagen.core import archive as arc
    from collagen.core import search
    from collagen.core.archive import ArchiveAnalyzer, open_archive
    from collagen.gui.archiveui import ArchivePanel

    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("COLLAGEN_MODELLE", str(tmp_path / "modelle"))
    arc.forget_archives()
    root = tmp_path / "Fotos"
    d = root / "2026" / "26-05-01 Reise"
    d.mkdir(parents=True)
    spots = [(51.0519, 13.7416), (51.053, 13.80), (49.568, 10.886), None]  # Dresden ×2, Herzogenaurach, no GPS
    for i, pos in enumerate(spots):
        make_photo(d / f"IMG_{i}.jpg", (1600, 1200), (50 * i, 120, 200), gps=pos, date=f"2026:05:01 1{i}:00:00")
    an = ArchiveAnalyzer(root, ["2026"], workers=2, log=lambda _m: None, ai=False)
    an.run()
    an.close()
    monkeypatch.setattr(search, "get_encoder", lambda: pytest.fail("no language model for places"))

    b = ArchivePanel(open_archive(root))
    b.show()
    wait(app, lambda: b.isVisible())
    assert "3 mit Aufnahmeort" in b.state.text()
    b.search.setText("Dresden")
    b.search.returnPressed.emit()
    assert {e.rel.rsplit("/", 1)[1] for e in b._entries} == {"IMG_0.jpg", "IMG_1.jpg"}
    assert b.summary.text().startswith("Zeigt alle 2 Fotos aus Dresden.")
    assert "1 Fotos ohne GPS-Position" in b.summary.text()
    tips = "\n".join(b.grid.item(i).toolTip() for i in range(b.grid.count()))
    assert "Aufgenommen in Blasewitz, Dresden" in tips
    b.search.setText("bayern")
    b.search.returnPressed.emit()
    assert [e.rel.rsplit("/", 1)[1] for e in b._entries] == ["IMG_2.jpg"]
    # in quotes: only searched in the photos (here the language model is missing)
    monkeypatch.setattr(search, "model_ready", lambda folder=None: False)
    monkeypatch.setattr(search, "missing_packages", lambda: [])
    b.search.setText("„Dresden“")
    b.search.returnPressed.emit()
    assert b.grid.count() == 0 and "Suchmodell" in b.summary.text()
    b.close()
    arc.forget_archives()
