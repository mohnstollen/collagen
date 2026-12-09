from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from conftest import make_photo

from collagen.core import archive as arc
from collagen.core.archive import ArchiveAnalyzer, content_id, find_root, lookup, open_archive, rel_key


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.delenv("COLLAGEN_KEIN_ARCHIV", raising=False)
    if "real_model" not in os.environ.get("PYTEST_CURRENT_TEST", ""):
        monkeypatch.setenv("COLLAGEN_MODELLE", str(tmp_path / "keine-modelle"))  # no AI unless a test fakes it
    arc.forget_archives()
    yield
    arc.forget_archives()


def _tree(root: Path) -> Path:
    """Two themed folders of 2026 like on the NAS, plus folders the NAS adds itself."""
    a = root / "2026" / "26-01-11 SchneeHerzoBase"
    b = root / "2026" / "26-01-13 Schneematsch Würzburg"
    a.mkdir(parents=True)
    b.mkdir(parents=True)
    for i in range(6):
        make_photo(a / f"IMG_{i}.jpg", (1600, 1200), (40 + 30 * i, 120, 200 - 25 * i),
                   date=f"2026:01:11 1{i}:00:00", blur=(i == 2))
    for i in range(3):
        make_photo(b / f"PXL_{i}.jpg", (1200, 1600), (200, 60 + 50 * i, 90), date=f"2026:01:13 0{i}:30:00")
    (root / "2026" / "@eaDir").mkdir()
    make_photo(root / "2026" / "@eaDir" / "thumb.jpg", (200, 150))
    (root / "2025").mkdir()
    make_photo(root / "2025" / "alt.jpg", (800, 600))
    return root


def _run(root: Path, only=("2026",), **kw):
    kw.setdefault("ai", None)
    an = ArchiveAnalyzer(root, list(only), workers=2, log=lambda _m: None, **kw)
    try:
        return an.run()
    finally:
        an.close()


def test_analyse_incrementally_and_recognise_moved_photos(tmp_path):
    root = _tree(tmp_path / "Fotos")
    st = _run(root)
    assert st.found == 9 and st.analysed == 9 and st.failed == 0  # @eaDir and 2025 left out
    assert (root / ".collagen" / "archiv.sqlite").is_file()
    status = json.loads((root / ".collagen" / "status.json").read_text())
    assert status["zustand"] == "fertig"

    st = _run(root)  # nothing changed
    assert st.analysed == 0 and st.unchanged == 9 and st.folders == 0

    a = root / "2026" / "26-01-11 SchneeHerzoBase"
    b = root / "2026" / "26-01-13 Schneematsch Würzburg"
    shutil.move(a / "IMG_0.jpg", b / "umbenannt.jpg")  # sorted into another folder
    (a / "IMG_1.jpg").unlink()
    make_photo(a / "neu.jpg", (1600, 1200), (10, 200, 10))
    st = _run(root)
    assert (st.analysed, st.reused, st.removed) == (1, 1, 2)

    arch = open_archive(root)
    folders = {f.folder: f.photos for f in arch.folders()}
    assert folders == {"2026/26-01-11 SchneeHerzoBase": 5, "2026/26-01-13 Schneematsch Würzburg": 4}
    entries = arch.folder_entries("2026/26-01-11 SchneeHerzoBase")
    assert [e.pick for e in entries] == [1, 2, 3, 4, 5]
    assert entries[-1].rel.endswith("IMG_2.jpg")  # the blurry one comes last
    assert "unscharf" in entries[-1].hints
    # previews of photos that are gone are cleaned up
    previews = list((root / ".collagen" / "vorschau").rglob("*.jpg"))
    assert len(previews) == 9


def test_unreadable_file_is_noted_once(tmp_path):
    root = _tree(tmp_path / "Fotos")
    bad = root / "2026" / "26-01-11 SchneeHerzoBase" / "kaputt.jpg"
    bad.write_bytes(b"not a jpeg")
    st = _run(root)
    assert st.failed == 1 and "kaputt.jpg" in st.errors[0]
    st = _run(root)
    assert st.failed == 0 and st.analysed == 0  # not retried while unchanged


def test_laptop_uses_nas_results_under_another_mount_path(tmp_path, monkeypatch):
    nas = _tree(tmp_path / "volume1" / "Fotos")
    _run(nas)
    # the laptop sees the share somewhere else (copy keeps size and time)
    laptop = tmp_path / "mnt" / "nas" / "Fotos"
    shutil.copytree(nas, laptop)
    folder = laptop / "2026" / "26-01-11 SchneeHerzoBase"
    assert find_root(folder) == laptop
    photo = folder / "IMG_3.jpg"

    from collagen.core import analysis, project

    def no_decoding(*_a, **_k):
        raise AssertionError("should come from the archive")

    monkeypatch.setattr(project, "read_info", no_decoding)
    monkeypatch.setattr(analysis, "measure", no_decoding)
    infos, failed = project.read_infos([photo])
    assert not failed and (infos[photo].width, infos[photo].height) == (1600, 1200)
    assert infos[photo].taken is not None
    m = analysis.measure_file(photo)
    assert len(m.phash) == 16

    hit = lookup(photo)
    assert hit is not None and hit[0].preview_path(hit[1]).is_file()

    # a photo edited on the laptop is no longer taken from the archive
    make_photo(photo, (1000, 1000), (0, 0, 0))
    os.utime(photo, (1, 1))
    assert lookup(photo) is None


def test_archive_disabled_by_environment(tmp_path, monkeypatch):
    root = _tree(tmp_path / "Fotos")
    _run(root)
    monkeypatch.setenv("COLLAGEN_KEIN_ARCHIV", "1")
    assert lookup(root / "2026" / "26-01-11 SchneeHerzoBase" / "IMG_3.jpg") is None


def test_favourites_first_hidden_never(tmp_path):
    root = _tree(tmp_path / "Fotos")
    _run(root)
    arch = open_archive(root)
    folder = "2026/26-01-11 SchneeHerzoBase"
    order = [e.rel for e in arch.best(folder, 10)]
    last, first = order[-1], order[0]
    arch.set_favourite(last, 1)
    arch.set_favourite(first, -1)
    best = [e.rel for e in arch.best(folder, 3)]
    assert best[0] == last and first not in best
    saved = json.loads((root / ".collagen" / "favoriten.json").read_text())
    assert saved["fotos"] == {last: 1, first: -1}
    arc.forget_archives()
    assert open_archive(root).favourites() == {last: 1, first: -1}


def test_new_snapshot_is_picked_up(tmp_path):
    root = _tree(tmp_path / "Fotos")
    _run(root)
    arch = open_archive(root)
    assert len(arch.folders()) == 2
    d = root / "2026" / "26-02-01 Fasching"
    d.mkdir()
    make_photo(d / "a.jpg", (900, 600))
    _run(root)
    assert arch.refresh(force=True)
    assert len(arch.folders()) == 3


def test_slow_copy_never_blocks_lookups(tmp_path, monkeypatch):
    """Copying a new snapshot over a slow network must not stop lookups
    (they run in the GUI thread while a project opens or a page changes)."""
    import threading
    import time

    root = _tree(tmp_path / "Fotos")
    _run(root)
    photo = root / "2026" / "26-01-11 SchneeHerzoBase" / "IMG_3.jpg"
    arch = open_archive(root)
    assert arch.entry(photo) is not None
    d = root / "2026" / "26-02-01 Fasching"
    d.mkdir()
    make_photo(d / "a.jpg", (900, 600))
    _run(root)

    gate = threading.Event()
    real_copy = shutil.copyfile

    def slow_copy(src, dst, **kw):
        gate.wait(10)  # the network is slow
        return real_copy(src, dst, **kw)

    monkeypatch.setattr(arc.shutil, "copyfile", slow_copy)
    t0 = time.monotonic()
    assert arc.archive_for(photo) is arch
    assert not arch.refresh(force=True, wait=False)  # starts the copy, returns at once
    assert arch.copying()
    assert arch.entry(photo) is not None and len(arch.folders()) == 2  # old state still served
    assert time.monotonic() - t0 < 2
    before = arch.generation
    gate.set()
    arch._copying.join(10)
    assert not arch.copying() and arch.generation == before + 1
    assert len(arch.folders()) == 3
    assert not arch.refresh(force=True)  # copy carries the NAS time: nothing new


def test_background_open_uses_earlier_copy(tmp_path, monkeypatch):
    root = _tree(tmp_path / "Fotos")
    _run(root)
    assert len(open_archive(root).folders()) == 2
    arc.forget_archives()
    d = root / "2026" / "26-02-01 Fasching"
    d.mkdir()
    make_photo(d / "a.jpg", (900, 600))
    _run(root)
    arch = open_archive(root, wait=False)  # earlier local copy: shown at once
    if arch._copying is not None:
        arch._copying.join(10)
    assert len(arch.folders()) == 3


def test_content_id_ignores_name_and_place(tmp_path):
    a = make_photo(tmp_path / "a.jpg", (400, 300))
    b = tmp_path / "x" / "b.jpg"
    b.parent.mkdir()
    shutil.copy(a, b)
    assert content_id(a) == content_id(b)
    make_photo(b, (400, 300), (1, 2, 3))
    assert content_id(a) != content_id(b)


def test_diverse_order_spreads_and_demotes():
    from datetime import datetime, timedelta

    from collagen.core.analysis import Metrics, Quality
    from collagen.core.photos import PhotoInfo
    from collagen.core.selection import diverse_order

    t0 = datetime(2026, 7, 1, 8)
    paths = [Path(f"p{i}.jpg") for i in range(6)]
    hashes = ["ffff0000ffff0000", "ffff0000ffff0001", "ffff0000ffff0003",  # three near-identical shots
              "0f0f0f0f0f0f0f0f", "123456789abcdef0", "fedcba9876543210"]
    scores = [90, 89, 88, 70, 60, 95]
    infos = {p: PhotoInfo(p, 4000, 3000, t0 + timedelta(hours=i * 2), 0, 0) for i, p in enumerate(paths)}
    ratings = {p: Quality(Metrics(100, 0, 0, 120, 50, h), s) for p, h, s in zip(paths, hashes, scores)}
    ratings[paths[5]].blurry = True
    order = diverse_order(paths, infos, ratings)
    assert sorted(order) == sorted(paths)
    assert order[0] == paths[0]
    # the look-alikes of p0 do not follow straight after it, the blurry one comes last
    assert set(order[1:3]) == {paths[3], paths[4]}
    assert order[-1] == paths[5]


def test_parse_interval():
    from collagen.archive_cli import parse_interval

    assert parse_interval("6h") == 6 * 3600
    assert parse_interval("30m") == 1800
    assert parse_interval("1d") == 86400
    assert parse_interval("90") == 90


def test_cli_analyse_status_best(tmp_path, capsys):
    from collagen.archive_cli import main

    root = _tree(tmp_path / "Fotos")
    assert main(["analysieren", str(root), "2026", "--prozesse", "2", "--nice", "0"]) == 0
    assert main(["status", str(root)]) == 0
    out = capsys.readouterr().out
    assert "Ordner: 2, Fotos: 9" in out
    assert main(["beste", str(root), "2026/26-01-13 Schneematsch Würzburg", "-n", "2"]) == 0
    lines = [l for l in capsys.readouterr().out.splitlines() if l.strip()]
    assert len(lines) == 2 and lines[0].strip().startswith("1.")


def test_folders_usable_while_first_run_is_going(tmp_path):
    """A long first run: finished folders are rated right away, not only at the end."""
    root = _tree(tmp_path / "Fotos")
    an = ArchiveAnalyzer(root, ["2026"], workers=2, log=lambda _m: None)
    st = an.run(limit=6)  # exactly the photos of the first folder (in name order)
    an.close()
    assert st.analysed == 6
    arch = open_archive(root)
    assert [f.folder for f in arch.folders()] == ["2026/26-01-11 SchneeHerzoBase"]
    assert len(arch.best("2026/26-01-11 SchneeHerzoBase", 3)) == 3
    st = _run(root)  # continues with the rest
    assert st.analysed == 3 and st.unchanged == 6
    assert arch.refresh(force=True) and len(arch.folders()) == 2


# ---------------------------------------------------------------- AI rating
class FakeRater:
    """Stands in for the CLIP model: bright photos are 'beautiful', a photo whose
    name contains 'screenshot' is unwanted; the embedding follows the colour."""

    def rate(self, img):
        import numpy as np

        from collagen.core.ai import AiResult

        arr = np.asarray(img.convert("RGB").resize((8, 8)), dtype=np.float32).ravel()
        e = arr / (np.linalg.norm(arr) or 1)
        e = np.concatenate([e, np.zeros(512 - len(e), dtype=np.float32)])
        mean = float(arr.mean())
        junk = 0.9 if mean > 225 else 0.1  # the "screenshot": almost white
        return AiResult(e, 3.0 + mean / 40, "Screenshot" if junk > 0.5 else "Landschaft", junk)


@pytest.fixture
def fake_ai(monkeypatch):
    from collagen.core import ai

    monkeypatch.setattr(ai, "available", lambda: True)
    monkeypatch.setattr(ai, "get_rater", lambda: FakeRater())


def test_ai_rating_added_to_existing_archive(tmp_path, fake_ai):
    root = _tree(tmp_path / "Fotos")
    shot = root / "2026" / "26-01-11 SchneeHerzoBase" / "Screenshot_1.jpg"
    make_photo(shot, (1080, 2340), (252, 252, 252))
    st = _run(root, ai=False)  # first without the model
    assert st.analysed == 10 and st.rated == 0
    st = _run(root)  # model installed later: only the rating is added, nothing analysed again
    assert (st.analysed, st.reused, st.rated, st.unchanged) == (0, 0, 10, 0)
    assert _run(root).rated == 0

    arch = open_archive(root)
    assert arch.ai_count() == 10
    entries = arch.folder_entries("2026/26-01-11 SchneeHerzoBase")
    # flagged photos (the screenshot and the blurry one) come last
    last = next(e for e in entries[-2:] if e.rel.endswith("Screenshot_1.jpg"))
    assert "unerwuenscht" in last.flags and "Screenshot?" in last.hints
    assert all("unerwuenscht" not in e.flags for e in entries[:-2])
    assert all(e.aesthetic is not None and e.tag for e in entries)
    # the laptop sees the rating in the metrics (and so in its own assessment)
    m = arch.entry(shot).metrics
    assert m.junk == pytest.approx(0.9) and m.tag == "Screenshot"
    # the embeddings are published too: the laptop searches with them
    assert arch.has_embeddings()
    emb = arch.embeddings(["2026/26-01-11 SchneeHerzoBase", "2026/26-01-13 Schneematsch Würzburg"])
    assert len(emb) == 10 and all(v.shape == (512,) for v in emb.values())
    assert abs(float(emb[rel_key(root, shot)] @ emb[rel_key(root, shot)]) - 1) < 1e-3
    assert arch.embeddings(["2025"]) == {}


def test_new_photos_get_ai_rating_in_the_same_pass(tmp_path, fake_ai):
    root = _tree(tmp_path / "Fotos")
    st = _run(root)
    assert st.analysed == 9 and st.rated == 9


def test_ai_required_but_missing(tmp_path, monkeypatch):
    from collagen.core import ai

    monkeypatch.setattr(ai, "available", lambda: False)
    root = _tree(tmp_path / "Fotos")
    with pytest.raises(RuntimeError, match="KI-Modell"):
        ArchiveAnalyzer(root, ["2026"], ai=True, log=lambda _m: None)


def test_assess_uses_aesthetic_and_flags_junk():
    from datetime import datetime

    from collagen.core.analysis import Metrics, assess
    from collagen.core.photos import PhotoInfo

    infos = [PhotoInfo(Path(f"{i}.jpg"), 4000, 3000, datetime(2026, 1, 1, 10, i), 0, 0) for i in range(3)]
    same = dict(sharpness=200.0, dark=0.01, bright=0.01, mean=120.0, contrast=50.0)
    ms = [Metrics(**same, phash=h, aesthetic=a, junk=j, tag=t)
          for h, a, j, t in (("0f0f0f0f0f0f0f0f", 6.5, 0.1, "Landschaft"),
                             ("f0f0f0f0f0f0f0f0", 4.0, 0.1, "Essen"),
                             ("123456789abcdef0", 6.0, 0.8, "Bildschirm/Display"))]
    q = assess(infos, ms)
    assert q[0].score > q[1].score
    assert q[2].junk and not q[0].junk and q[2].score < q[1].score
    assert "Bildschirm/Display?" in q[2].hints


def test_diverse_order_knows_same_scene_from_embeddings():
    import numpy as np
    from datetime import datetime, timedelta

    from collagen.core.analysis import Metrics, Quality
    from collagen.core.photos import PhotoInfo
    from collagen.core.selection import diverse_order

    paths = [Path(f"p{i}.jpg") for i in range(3)]
    # different pixels (hashes far apart) and hours apart, but the same scene for CLIP
    hashes = ["0f0f0f0f0f0f0f0f", "f0f0f0f0f0f0f0f0", "123456789abcdef0"]
    infos = {p: PhotoInfo(p, 4000, 3000, datetime(2026, 7, 1) + timedelta(hours=5 * i), 0, 0)
             for i, p in enumerate(paths)}
    ratings = {p: Quality(Metrics(100, 0, 0, 120, 50, h), s) for p, h, s in zip(paths, hashes, (90, 85, 70))}
    a = np.zeros(512, dtype=np.float32)
    a[0] = 1
    b = a.copy()
    b[1] = 0.1
    c = np.zeros(512, dtype=np.float32)
    c[5] = 1
    emb = {paths[0]: a, paths[1]: b / np.linalg.norm(b), paths[2]: c}
    assert diverse_order(paths, infos, ratings) == paths
    assert diverse_order(paths, infos, ratings, emb) == [paths[0], paths[2], paths[1]]


def test_categories_and_preprocessing():
    import numpy as np
    from PIL import Image

    from collagen.core import ai

    cats = ai._Categories()
    assert "Screenshot" in cats.labels and cats.junk.sum() >= 5
    k = cats.labels.index("Landschaft")
    tag, junk = cats.classify(cats.emb[k])
    assert tag == "Landschaft" and junk < 0.5
    tag, junk = cats.classify(cats.emb[cats.labels.index("Screenshot")])
    assert junk > 0.5
    x = ai.preprocess(Image.new("RGB", (4000, 1000), (255, 0, 0)))
    assert x.shape == (1, 3, 224, 224) and x.dtype == np.float32
    e = np.random.default_rng(1).normal(size=512).astype(np.float32)
    back = ai.from_blob(ai.to_blob(e / np.linalg.norm(e)))
    assert float(back @ (e / np.linalg.norm(e))) > 0.999


@pytest.mark.skipif(not __import__("collagen.core.ai", fromlist=["available"]).available(),
                    reason="KI-Modell nicht installiert (COLLAGEN_MODELLE)")
def test_real_model_rates_photo_and_screenshot(tmp_path):
    from PIL import Image, ImageDraw

    from collagen.core import ai

    r = ai.Rater()
    shot = Image.new("RGB", (1080, 2340), "white")
    d = ImageDraw.Draw(shot)
    for i in range(30):
        d.text((60, 220 + i * 65), "Nachricht: Treffen wir uns um 18 Uhr am Bahnhof?", fill="black", font_size=34)
    res = r.rate(shot)
    assert res.junk > 0.5 and res.aesthetic < 4
    photo = Image.open(make_photo(tmp_path / "x.jpg", (1600, 1200)))
    assert r.rate(photo).embedding.shape == (512,)



def test_folder_month():
    from datetime import datetime

    from collagen.core.archive import folder_month

    assert folder_month("2026/26-10-24 RadtourKanal") == (2026, 10)
    assert folder_month("2026/2026-07 Urlaub") == (2026, 7)
    assert folder_month("2025/25_12_24 Weihnachten") == (2025, 12)
    assert folder_month("2026/Sonstiges") is None
    assert folder_month("2026/Sonstiges", datetime(2026, 3, 5)) == (2026, 3)


def _entry(rel, aes=None, tag="", junk=None, score=50.0, day=1, phash="0f0f0f0f0f0f0f0f"):
    from datetime import datetime

    from collagen.core.analysis import Metrics
    from collagen.core.archive import Entry

    m = Metrics(100, 0, 0, 120, 50, phash)
    return Entry(rel, 1000, 0.0, 4000, 3000, datetime(2026, 10, day, 12), m, 1600, rel, score, "", "",
                 None, True, 1, aes, tag, junk)


def test_choose_filters_by_grade_category_and_junk(tmp_path):
    root = _tree(tmp_path / "Fotos")
    _run(root)
    arch = open_archive(root)
    es = [_entry("a/1.jpg", 6.5, "Landschaft"), _entry("a/2.jpg", 5.0, "Essen"),
          _entry("a/3.jpg", 6.8, "Bildschirm/Display", junk=0.9), _entry("a/4.jpg", None),
          _entry("a/5.jpg", 4.2, "Landschaft")]
    ch = arch.choose(es, 10)
    assert [e.rel for e in ch.entries] == ["a/1.jpg", "a/2.jpg", "a/4.jpg", "a/5.jpg"]  # display hidden
    assert ch.tags == {"Landschaft": 2, "Essen": 1, "Bildschirm/Display": 1}
    ch = arch.choose(es, 10, min_grade=6.0)
    assert [e.rel for e in ch.entries] == ["a/1.jpg"] and ch.unrated == 1 and ch.total == 5
    assert [e.rel for e in arch.choose(es, 10, tag="Landschaft").entries] == ["a/1.jpg", "a/5.jpg"]
    assert "a/3.jpg" in [e.rel for e in arch.choose(es, 10, show_junk=True).entries]
    # a favourite stays (first), whatever its grade
    arch.set_favourite("a/5.jpg", 1)
    assert [e.rel for e in arch.choose(es, 10, min_grade=6.0).entries] == ["a/5.jpg", "a/1.jpg"]
    arch.set_favourite("a/2.jpg", -1)
    assert "a/2.jpg" not in [e.rel for e in arch.choose(es, 10).entries]
    assert "a/2.jpg" in [e.rel for e in arch.choose(es, 10, show_hidden=True).entries]


def test_choose_portrait_or_landscape(tmp_path):
    from dataclasses import replace

    root = _tree(tmp_path / "Fotos")
    _run(root)
    arch = open_archive(root)
    quer = _entry("a/quer.jpg", 6.0)
    hoch = replace(_entry("a/hoch.jpg", 6.0), width=3000, height=4000)
    square = replace(_entry("a/quadrat.jpg", 6.0), width=3000, height=3000)
    es = [quer, hoch, square]
    assert [e.rel for e in arch.choose(es, 10, shape="hoch").entries] == ["a/hoch.jpg"]
    assert [e.rel for e in arch.choose(es, 10, shape="quer").entries] == ["a/quer.jpg"]
    assert len(arch.choose(es, 10).entries) == 3


def test_choose_across_folders_spreads_over_days(tmp_path):
    root = _tree(tmp_path / "Fotos")
    _run(root)
    arch = open_archive(root)
    hashes = ["0f0f0f0f0f0f0f0f", "f0f0f0f0f0f0f0f0", "123456789abcdef0", "fedcba9876543210",
              "00ff00ff00ff00ff", "ff00ff00ff00ff00"]
    # a great tour with many photos on day 3 and a single good photo on day 20
    tour = [_entry(f"26-10-03 Tour/{i}.jpg", 6.6 - i * 0.05, score=80, day=3, phash=hashes[i]) for i in range(5)]
    other = [_entry("26-10-20 Nebel/1.jpg", 6.0, score=70, day=20, phash=hashes[5])]
    ch = arch.choose(tour + other, 2, across=True)
    assert [e.rel for e in ch.entries] == ["26-10-03 Tour/0.jpg", "26-10-20 Nebel/1.jpg"]
    # within one folder the NAS order is kept
    assert [e.rel for e in arch.choose(tour, 2).entries] == ["26-10-03 Tour/0.jpg", "26-10-03 Tour/1.jpg"]



def test_face_filters(tmp_path):
    from collagen.core.archive import face_kinds

    root = _tree(tmp_path / "Fotos")
    _run(root)
    arch = open_archive(root)

    def with_faces(rel, faces):
        e = _entry(rel, 6.0)
        e.metrics.faces = faces
        return e

    portrait = with_faces("a/portrait.jpg", [[0.3, 0.2, 0.3, 0.35, 0.95]])
    group = with_faces("a/gruppe.jpg", [[0.1 * i, 0.3, 0.06, 0.08, 0.9] for i in range(4)])
    far = with_faces("a/weit.jpg", [[0.5, 0.5, 0.025, 0.03, 0.9]])  # a stranger far behind
    landscape = with_faces("a/land.jpg", [])
    es = [portrait, group, far, landscape]
    assert face_kinds(portrait.metrics) == {"", "mit", "portraet"}
    assert face_kinds(group.metrics) == {"", "mit", "gruppe"}
    assert face_kinds(far.metrics) == {""}  # neither "with faces" nor "without"
    assert face_kinds(None) is None

    def rels(**kw):
        return [e.rel for e in arch.choose(es, 10, **kw).entries]

    assert rels(faces="mit") == ["a/portrait.jpg", "a/gruppe.jpg"]
    assert rels(faces="ohne") == ["a/land.jpg"]
    assert rels(faces="portraet") == ["a/portrait.jpg"]
    assert rels(faces="gruppe") == ["a/gruppe.jpg"]
    ch = arch.choose(es, 10)
    assert ch.faces == {"": 4, "mit": 2, "ohne": 1, "portraet": 1, "gruppe": 1}
