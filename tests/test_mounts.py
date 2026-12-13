"""Photos on a network share that is now mounted under another server name."""

import json
from pathlib import Path

from PIL import Image

from collagen.core import mounts
from collagen.core.calendar import load_document
from collagen.core.project import Project


def _setup(tmp_path, monkeypatch):
    gvfs = tmp_path / "run" / "gvfs"
    new = gvfs / "smb-share:server=dxp2800-750e.local,share=fotos"
    (new / "2026" / "26-01-03 Anbetung").mkdir(parents=True)
    photo = new / "2026" / "26-01-03 Anbetung" / "IMG_1.jpg"
    Image.new("RGB", (40, 30), "red").save(photo)
    (gvfs / "smb-share:server=dxp2800-750e.local,share=andere").mkdir()
    monkeypatch.setattr(mounts, "_gvfs_dirs", lambda: [gvfs])
    mounts.clear_cache()
    old = gvfs / "smb-share:server=192.168.178.147,share=fotos" / "2026" / "26-01-03 Anbetung" / "IMG_1.jpg"
    return gvfs, old, photo


def test_relocate_to_other_server_name(tmp_path, monkeypatch):
    _, old, photo = _setup(tmp_path, monkeypatch)
    assert mounts.relocate(old) == photo


def test_relocate_keeps_existing_and_foreign_paths(tmp_path, monkeypatch):
    _, _, photo = _setup(tmp_path, monkeypatch)
    assert mounts.relocate(photo) == photo
    other = tmp_path / "local" / "x.jpg"
    assert mounts.relocate(other) == other
    gone = tmp_path / "run" / "gvfs" / "smb-share:server=x,share=weg" / "a.jpg"
    assert mounts.relocate(gone) == gone


def test_project_opens_with_renamed_mount(tmp_path, monkeypatch):
    gvfs, old, photo = _setup(tmp_path, monkeypatch)
    prj = Project(photos=[old], watch_folder=old.parent)
    proj_dir = tmp_path / "home" / "Projekte"
    proj_dir.mkdir(parents=True)
    path = proj_dir / "Jan.collagen"
    prj.save(path)  # stored relative, via the old server name
    assert "192.168.178.147" in json.loads(path.read_text())["photos"][0]
    doc = load_document(path)
    assert doc.photos == [photo]
    assert doc.watch_folder == photo.parent
    assert doc.missing_files() == []
