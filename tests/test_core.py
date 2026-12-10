from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from conftest import make_photo
from iccgen import display_p3_icc

from collagen.core import units
from collagen.core.layout import LayoutRequest, Rect, Thresholds, cell_dpi, crop_loss, suggest, zone_overlap
from collagen.core.photos import expand_paths, load_image, read_info, scan_folder, sort_photos
from collagen.core.profiles import Profile, ProfileStore, Zone, lidl_a3_portrait
from collagen.core.render import Crop, Style, content_area, crop_box, export, render


def test_mm_to_px_lidl():
    p = lidl_a3_portrait()
    assert p.size_px == (3608, 3735)
    assert units.mm_to_px(25.4, 300) == 300


def test_thresholds():
    th = Thresholds()
    assert th.status(250) == "green"
    assert th.status(200) == "green"
    assert th.status(150) == "yellow"
    assert th.status(119) == "red"


def test_profile_store_roundtrip(tmp_path):
    store = ProfileStore(tmp_path)
    names = [p.name for p in store.list()]
    assert names == ["Lidl Fotos – Wandkalender A3 hoch"]
    custom = Profile("Test 20x30", 200, 300, bleed_mm=2, zones=[Zone("Loch", "ellipse", 90, -10, 20, 20)])
    store.save(custom)
    loaded = store.get("Test 20x30")
    assert loaded is not None and loaded.zones[0].kind == "ellipse"
    assert loaded.size_px == (units.mm_to_px(204, 300), units.mm_to_px(304, 300))
    with pytest.raises(ValueError):
        store.save(lidl_a3_portrait())
    assert store.delete("Test 20x30")


def test_scan_and_sort(photo_dir):
    (photo_dir / ".hidden.jpg").write_bytes(b"x")
    (photo_dir / "notes.txt").write_text("x")
    files = scan_folder(photo_dir)
    assert [f.name for f in files] == ["a_quer.jpg", "b_hoch.jpg", "c_quer.jpg", "d_whatsapp.jpg", "e_hoch.png"]
    photos = [read_info(f) for f in files]
    by_date = [p.path.name for p in sort_photos(photos, "date")]
    assert by_date[:4] == ["b_hoch.jpg", "d_whatsapp.jpg", "a_quer.jpg", "c_quer.jpg"]
    assert len(expand_paths([photo_dir, files[0]])) == 5


def test_exif_orientation(tmp_path):
    path = make_photo(tmp_path / "rot.jpg", (600, 400), orientation=6)
    info = read_info(path)
    assert (info.width, info.height) == (400, 600)
    img, scale = load_image(path)
    assert img.size == (400, 600) and scale == pytest.approx(1.0)


def test_heic_and_draft(tmp_path):
    heic = make_photo(tmp_path / "iphone.heic", (800, 600), orientation=6)
    info = read_info(heic)
    img, _ = load_image(heic)
    assert img.size == (info.width, info.height)
    big = make_photo(tmp_path / "big.jpg", (4000, 3000))
    small, scale = load_image(big, min_scale=0.1)
    assert small.width >= 400 and scale < 0.5


def test_display_p3_converted(tmp_path):
    p3 = make_photo(tmp_path / "p3.png", (64, 64), color=(200, 100, 50), icc=display_p3_icc())
    plain = make_photo(tmp_path / "plain.png", (64, 64), color=(200, 100, 50))
    a, _ = load_image(p3)
    b, _ = load_image(plain)
    ra, ga, ba = a.resize((1, 1)).getpixel((0, 0))
    rb, gb, bb = b.resize((1, 1)).getpixel((0, 0))
    assert ra > rb and ba < bb  # P3 colours become more saturated in sRGB


def test_crop_and_dpi():
    assert crop_loss(1.5, 1.5) == 0
    assert crop_loss(2.0, 1.0) == pytest.approx(0.5)
    # 4032 px across 100 mm ≈ 1024 dpi
    assert cell_dpi(4032, 3024, Rect(0, 0, 100, 75)) == pytest.approx(4032 / (100 / 25.4))
    # zoom halves the resolution
    assert cell_dpi(4032, 3024, Rect(0, 0, 100, 75), zoom=2) == pytest.approx(4032 / 2 / (100 / 25.4))
    box = crop_box(4000, 3000, 1.0, Crop(zoom=1, cx=0.0, cy=0.5))
    assert box == (0.0, 0.0, 3000.0, 3000.0)


def test_zone_overlap():
    z = [Zone("strip", "rect", 0, 0, 100, 10)]
    assert zone_overlap(Rect(0, 0, 100, 100), z) == pytest.approx(0.1)
    assert zone_overlap(Rect(0, 20, 100, 100), z) == 0


def _request(sizes, area=Rect(0, 0, 300, 300), **kw):
    return LayoutRequest([w / h for w, h in sizes], list(sizes), area, **kw)


@pytest.mark.parametrize("n", [1, 2, 3, 5, 9, 16])
@pytest.mark.parametrize("kind", ["auto", "grid", "mosaic", "hero"])
def test_layouts_fill_area_without_overlap(n, kind):
    sizes = [(4032, 3024) if i % 3 else (3024, 4032) for i in range(n)]
    req = _request(sizes, gap=3)
    layouts = suggest(req, kind)
    assert layouts
    for lay in layouts:
        assert sorted(c.photo for c in lay.cells) == list(range(n))
        for c in lay.cells:
            r = c.rect
            assert r.x >= -1e-6 and r.y >= -1e-6 and r.x + r.w <= 300 + 1e-6 and r.y + r.h <= 300 + 1e-6
        for i, a in enumerate(lay.cells):
            for b in lay.cells[i + 1 :]:
                ox = min(a.rect.x + a.rect.w, b.rect.x + b.rect.w) - max(a.rect.x, b.rect.x)
                oy = min(a.rect.y + a.rect.h, b.rect.y + b.rect.h) - max(a.rect.y, b.rect.y)
                assert ox <= 1e-6 or oy <= 1e-6


def test_seed_is_reproducible_and_varies():
    sizes = [(4032, 3024), (3024, 4032), (4000, 2250), (1600, 1200), (1800, 2400), (4032, 3024)]
    a = suggest(_request(sizes), seed=5)
    b = suggest(_request(sizes), seed=5)
    assert [x.signature() for x in a] == [x.signature() for x in b]
    sigs = {suggest(_request(sizes), seed=s)[0].signature() for s in range(1, 8)}
    assert len(sigs) > 1


def test_focus_photo_gets_largest_cell():
    sizes = [(4032, 3024)] * 5
    req = _request(sizes, focus={3})
    lay = suggest(req, "hero")[0]
    largest = max(lay.cells, key=lambda c: c.rect.area)
    assert largest.photo == 3


def test_low_res_photo_gets_small_cell():
    sizes = [(4032, 3024), (4032, 3024), (800, 600)]
    lay = suggest(_request(sizes), "hero")[0]
    small = next(c for c in lay.cells if c.photo == 2)
    assert small.rect.area < max(c.rect.area for c in lay.cells)


def test_keep_order_grid():
    sizes = [(3000, 3000)] * 4
    lay = suggest(_request(sizes, keep_order=True, columns=2), "grid")[0]
    ordered = sorted(lay.cells, key=lambda c: (round(c.rect.y), c.rect.x))
    assert [c.photo for c in ordered] == [0, 1, 2, 3]


def test_render_and_export(photo_dir, tmp_path):
    profile = Profile("Klein", 100, 80, dpi=150, bleed_mm=2)
    photos = [read_info(p) for p in scan_folder(photo_dir)]
    style = Style(gap_mm=2, margin_mm=0, border_mm=1, border_color="#000000", radius_mm=2)
    req = LayoutRequest(
        [p.aspect for p in photos],
        [(p.width, p.height) for p in photos],
        content_area(profile, style),
        gap=2,
        border=1,
    )
    lay = suggest(req)[0]
    out = tmp_path / "out.jpg"
    report = export(out, profile, lay, photos, style=style)
    with Image.open(out) as im:
        assert im.size == profile.size_px
        assert im.mode == "RGB"
        assert round(im.info["dpi"][0]) == 150
        assert im.info.get("icc_profile")
    assert report.worst is not None and report.worst.status == "green"
    preview = render(profile, lay, photos, style=style, scale=0.25)
    assert preview.width == round(profile.size_px[0] * 0.25)


def test_export_png_and_background_kinds(photo_dir, tmp_path):
    from collagen.core.render import Background

    profile = Profile("Klein", 60, 40, dpi=100)
    photos = [read_info(p) for p in scan_folder(photo_dir)][:2]
    req = LayoutRequest([p.aspect for p in photos], [(p.width, p.height) for p in photos], Rect(5, 5, 50, 30))
    lay = suggest(req)[0]
    for bg in (Background("gradient", "#ff0000", "#0000ff"), Background("blur", blur_photo=1)):
        out = tmp_path / f"{bg.kind}.png"
        export(out, profile, lay, photos, style=Style(margin_mm=5, background=bg))
        with Image.open(out) as im:
            assert im.size == profile.size_px
            corner = im.convert("RGB").getpixel((1, 1))
            assert corner != (255, 255, 255)


def test_project_roundtrip_and_relink(photo_dir, tmp_path):
    from collagen.core.project import Project, read_infos

    files = scan_folder(photo_dir)
    infos, failed = read_infos(files)
    assert not failed
    prj = Project(watch_folder=photo_dir)
    prj.add_photos(files, infos)
    prj.focus.add(files[0])
    req, paths = prj.layout_request(infos)
    prj.apply_layout(suggest(req)[0], paths)
    prj.crops[files[1]] = Crop(1.5, 0.3, 0.6)
    prj.place_photo(0, prj.cells[1].path)  # swap
    path = tmp_path / "januar.collagen"
    prj.save(path)
    raw = path.read_text()
    assert str(tmp_path) not in raw  # relative paths only

    loaded = Project.load(path)
    assert loaded.photos == prj.photos
    assert [c.path for c in loaded.cells] == [c.path for c in prj.cells]
    assert loaded.crops[files[1]].zoom == 1.5
    assert loaded.focus == {files[0]}

    moved = tmp_path / "verschoben"
    photo_dir.rename(moved)
    loaded = Project.load(path)
    assert len(loaded.missing_files()) == 5
    found = loaded.relink(tmp_path)
    assert len(found) == 5 and not loaded.missing_files()
    assert all(c.path.parent == moved for c in loaded.cells)


def test_add_photos_to_pool_only(photo_dir):
    from collagen.core.project import Project, read_infos

    files = scan_folder(photo_dir)
    infos, _ = read_infos(files)
    prj = Project()
    prj.add_photos(files, infos, use=False)
    assert prj.active_photos() == [] and len(prj.photos) == 5


def test_place_unused_photo_marks_old_as_unused(photo_dir):
    from collagen.core.project import Project, read_infos

    files = scan_folder(photo_dir)
    infos, _ = read_infos(files)
    prj = Project()
    prj.add_photos(files, infos)
    prj.excluded.add(files[4])
    req, paths = prj.layout_request(infos)
    prj.apply_layout(suggest(req)[0], paths)
    old = prj.cells[0].path
    prj.place_photo(0, files[4])
    assert prj.cells[0].path == files[4]
    assert old in prj.excluded and files[4] not in prj.excluded


def _scene(seed: int) -> Image.Image:
    import numpy as np

    r = np.random.default_rng(seed)
    base = r.normal(0, 1, (60, 80, 3)).cumsum(0).cumsum(1)
    base = (base - base.min()) / np.ptp(base) * 255
    a = np.asarray(Image.fromarray(base.astype("uint8")).resize((1600, 1200), Image.Resampling.BICUBIC)).astype(float)
    a += r.normal(0, 4, a.shape)
    for _ in range(30):
        x, y = r.integers(0, 1500), r.integers(0, 1100)
        a[y : y + 80, x : x + 5] = r.integers(0, 255)
    return Image.fromarray(a.clip(0, 255).astype("uint8"))


def test_quality_analysis(tmp_path):
    from PIL import ImageEnhance, ImageFilter

    from collagen.core.analysis import AnalysisCache, assess, measure_many

    imgs = {f"s{i}": _scene(i) for i in range(1, 5)}
    imgs["s1_kopie"] = imgs["s1"].crop((10, 10, 1590, 1190)).resize((1600, 1200))
    imgs["s2_unscharf"] = imgs["s2"].filter(ImageFilter.GaussianBlur(6))
    imgs["s3_dunkel"] = ImageEnhance.Brightness(imgs["s3"]).enhance(0.1)
    paths = []
    for name, im in imgs.items():
        p = tmp_path / f"{name}.jpg"
        im.save(p, quality=90)
        paths.append(p)
    cache = AnalysisCache(tmp_path / "a.sqlite")
    metrics = measure_many(paths, cache)
    assert len(metrics) == len(paths)
    assert cache.get(__import__("collagen.core.photos", fromlist=["file_key"]).file_key(paths[0])) is not None
    infos = [read_info(p) for p in paths]
    q = dict(zip([p.stem for p in paths], assess(infos, [metrics[p] for p in paths])))
    assert q["s2_unscharf"].blurry and not q["s2"].blurry
    assert q["s3_dunkel"].dark
    assert q["s1"].group is not None and q["s1"].group == q["s1_kopie"].group
    assert q["s1"].best_in_group != q["s1_kopie"].best_in_group
    assert q["s4"].group is None
    assert q["s2"].score > q["s2_unscharf"].score


@pytest.mark.parametrize("n", [1, 2, 5, 9])
def test_strip_fills_area_without_overlap(n):
    sizes = [(4032, 3024)] * n
    for lay in suggest(_request(sizes, gap=3), "strip"):
        assert lay.kind == ("strip" if n > 1 else "grid")
        assert sorted(c.photo for c in lay.cells) == list(range(n))
        for c in lay.cells:
            r = c.rect
            assert r.x >= -1e-6 and r.y >= -1e-6 and r.x + r.w <= 300 + 1e-6 and r.y + r.h <= 300 + 1e-6


@pytest.mark.parametrize("kind", ["scatter", "polaroid"])
@pytest.mark.parametrize("n", [1, 4, 12])
def test_free_layouts_stay_on_page(kind, n):
    from collagen.core.layout import rotated_half_extents

    sizes = [(4032, 3024) if i % 2 else (3024, 4032) for i in range(n)]
    req = _request(sizes, max_angle=12)
    layouts = suggest(req, kind, seed=3)
    assert layouts
    for lay in layouts:
        assert lay.kind == kind
        assert (lay.frame == "polaroid") == (kind == "polaroid")
        assert sorted(c.photo for c in lay.cells) == list(range(n))
        for c in lay.cells:
            assert abs(c.angle) <= 12 + 1e-6
            hx, hy = rotated_half_extents(c.rect.w, c.rect.h, c.angle)
            cx, cy = c.rect.x + c.rect.w / 2, c.rect.y + c.rect.h / 2
            assert cx - hx >= -1e-6 and cy - hy >= -1e-6
            assert cx + hx <= 300 + 1e-6 and cy + hy <= 300 + 1e-6
    assert suggest(req, kind, seed=3)[0].signature() == layouts[0].signature()


@pytest.mark.parametrize("shape", ["heart", "circle", "star", "text"])
def test_shape_layout_cells_inside_shape_box(shape):
    from collagen.core.shapes import ShapeSpec

    n = 10
    req = _request([(4032, 3024)] * n, shape=ShapeSpec(shape, "27"))
    layouts = suggest(req, "shape")
    assert layouts
    for lay in layouts:
        assert lay.kind == "shape" and lay.shape == ShapeSpec(shape, "27")
        assert sorted(c.photo for c in lay.cells) == list(range(n))
        b = lay.shape_box
        for c in lay.cells:
            r = c.rect
            assert r.x >= b.x - 1e-6 and r.y >= b.y - 1e-6
            assert r.x + r.w <= b.x + b.w + 1e-6 and r.y + r.h <= b.y + b.h + 1e-6


def test_render_polaroid_and_heart(photo_dir):
    import numpy as np

    from collagen.core.render import Background
    from collagen.core.shapes import ShapeSpec

    profile = Profile("Test", 100, 100, 100)
    files = scan_folder(photo_dir)
    infos = [read_info(f) for f in files]
    req = LayoutRequest([i.aspect for i in infos], [(i.width, i.height) for i in infos],
                        content_area(profile, Style()), shape=ShapeSpec("heart"))
    bg = Background("color", "#204060")
    for kind in ("polaroid", "shape"):
        lay = suggest(req, kind)[0]
        img = np.asarray(render(profile, lay, infos, {}, Style(background=bg, shadow=True)).convert("RGB"))
        assert img.shape[:2] == (units.mm_to_px(100, 100), units.mm_to_px(100, 100))
        corner = img[2, 2]
        assert abs(int(corner[0]) - 0x20) < 4 and abs(int(corner[2]) - 0x60) < 4  # background stays free
        if kind == "polaroid":
            assert (img.reshape(-1, 3) == np.array([0xfb, 0xfa, 0xf6])).all(axis=1).sum() > 100  # card colour


def test_project_roundtrip_angle_and_shape(photo_dir, tmp_path):
    from collagen.core.project import Project, read_infos
    from collagen.core.shapes import ShapeSpec

    files = scan_folder(photo_dir)
    infos, _ = read_infos(files)
    prj = Project()
    prj.add_photos(files, infos)
    prj.layout_kind = "polaroid"
    req, paths = prj.layout_request(infos)
    prj.apply_layout(suggest(req, "polaroid", seed=5)[0], paths)
    assert any(c.angle for c in prj.cells)
    path = tmp_path / "p.collagen"
    prj.save(path)
    loaded = Project.load(path)
    assert loaded.frame == "polaroid"
    assert [c.angle for c in loaded.cells] == pytest.approx([c.angle for c in prj.cells], abs=1e-3)

    prj.layout_kind = "shape"
    prj.shape_spec = ShapeSpec("text", "2027")
    req, paths = prj.layout_request(infos)
    prj.apply_layout(suggest(req, "shape")[0], paths)
    prj.save(path)
    loaded = Project.load(path)
    assert loaded.shape_spec == ShapeSpec("text", "2027")
    assert loaded.shape == ShapeSpec("text", "2027")
    b1, b2 = loaded.shape_box, prj.shape_box
    assert (b1.x, b1.y, b1.w, b1.h) == pytest.approx((b2.x, b2.y, b2.w, b2.h), abs=1e-3)
    assert loaded.frame == "plain"


def test_match_page_names():
    from collagen.core.calendar import match_page

    cases = {"00_Deckblatt": 0, "01_Januar": 1, "1 Jan": 1, "Januar 2027": 1, "2027-03": 3, "März": 3,
             "maerz": 3, "Mai-Ausflug": 5, "12_Dezember": 12, "Titelbild": 0, "Urlaub": None, "13 Foo": None}
    for name, page in cases.items():
        assert match_page(name) == page, name


def test_build_calendar_from_folders_and_dates(calendar_dir):
    from collagen.core.calendar import build_calendar

    imp = build_calendar(calendar_dir, "folders")
    assert imp.found == {0: 3, 1: 4, 2: 4, 3: 3} and not imp.failed
    cal = imp.calendar
    assert cal.pages[1].watch_folder == calendar_dir / "01_Januar"
    assert cal.pages[1].cells == [] and cal.pages[1].excluded == set(cal.pages[1].photos)  # pool only
    assert all(p.style is cal.pages[0].style and p.profile is cal.pages[0].profile for p in cal.pages)

    imp = build_calendar(calendar_dir, "date", year=2027, use=True)
    # the cover photos are dated January; undated photos end up in the cover pool
    assert imp.found[1] == 6 and imp.found[2] == 3 and imp.found[3] == 3
    assert len(imp.unassigned) == 2 and set(imp.calendar.pages[0].photos) == set(imp.unassigned)
    assert imp.calendar.pages[0].active_photos() == []


def test_calendar_duplicates_roundtrip_and_shared_style(calendar_dir, tmp_path):
    from collagen.core.calendar import Calendar, build_calendar, load_document
    from collagen.core.project import Project

    imp = build_calendar(calendar_dir, "folders", use=True)
    cal = imp.calendar
    for p in cal.pages:
        if p.needs_relayout():
            p.relayout(imp.infos)
    assert [len(p.cells) for p in cal.pages[:5]] == [3, 4, 4, 3, 0]
    dupes = cal.duplicates()
    assert list(dupes.values()) == [[1, 2]]
    assert list(cal.duplicates_on(2).values()) == [[1]]
    assert cal.duplicates_on(3) == {}

    cal.pages[3].layout_kind = "polaroid"
    cal.current = 3
    path = tmp_path / "kalender.collagen"
    cal.save(path)
    assert str(tmp_path) not in path.read_text()
    loaded = load_document(path)
    assert isinstance(loaded, Calendar) and loaded.current == 3
    assert loaded.root == calendar_dir and loaded.pages[3].layout_kind == "polaroid"
    assert [len(p.cells) for p in loaded.pages] == [len(p.cells) for p in cal.pages]
    assert loaded.pages[1].watch_folder == calendar_dir / "01_Januar"
    assert all(p.style is loaded.pages[0].style for p in loaded.pages)
    assert not any(p.needs_relayout() for p in loaded.pages if p.cells)

    # a shared margin change makes the other pages stale until they are laid out again
    loaded.pages[0].style.margin_mm = 12
    assert loaded.pages[1].needs_relayout()
    loaded.pages[1].relayout(imp.infos)
    assert not loaded.pages[1].needs_relayout()
    assert min(c.rect.x for c in loaded.pages[1].cells) >= 12 - 1e-6

    single = Project()
    single.save(tmp_path / "einzeln.collagen")
    assert isinstance(load_document(tmp_path / "einzeln.collagen"), Project)


def test_export_calendar_names_and_relayout(calendar_dir, tmp_path):
    from collagen.core.calendar import build_calendar, export_calendar, export_summary
    from collagen.core.profiles import Profile

    imp = build_calendar(calendar_dir, "folders", use=True)
    cal = imp.calendar
    small = Profile("Klein", 60, 60, 100)
    cal.share_from(type(cal.pages[0])(profile=small, style=cal.pages[0].style))
    out = tmp_path / "Export"
    steps = []
    results = export_calendar(out, cal, imp.infos, progress=lambda d, t: steps.append((d, t)))
    names = sorted(p.name for p in out.iterdir())
    assert names == ["00_Deckblatt.jpg", "01_Januar.jpg", "02_Februar.jpg", "03_März.jpg"]
    assert all(r.report is not None for r in results) and steps[-1] == (4, 4)
    with Image.open(out / "01_Januar.jpg") as im:
        assert im.size == (units.mm_to_px(60, 100), units.mm_to_px(60, 100))
    assert "01_Januar" in export_summary(results, out)


def test_auto_crop_keeps_faces_in_view():
    from collagen.core.faces import auto_crop, face_cut
    from collagen.core.render import Crop

    # 3:2 landscape, face at the right edge, square cell -> window moves right
    c = auto_crop(3000, 2000, 1.0, [[0.8, 0.3, 0.1, 0.15, 0.95]])
    x0, _y0, x1, _y1 = crop_box(3000, 2000, 1.0, c)
    assert x0 <= 0.8 * 3000 and x1 >= 0.9 * 3000
    # portrait into a wide cell: face near the top stays visible incl. hair
    c = auto_crop(2000, 3000, 1.6, [[0.4, 0.08, 0.2, 0.13, 0.9]])
    _x0, y0, _x1, y1 = crop_box(2000, 3000, 1.6, c)
    assert y0 <= 0.08 * 3000 and y1 >= 0.21 * 3000
    # no faces or same aspect: centred
    assert auto_crop(3000, 2000, 1.0, []) == Crop()
    assert auto_crop(3000, 2000, 1.5, [[0.8, 0.3, 0.1, 0.15, 0.9]]) == Crop()
    # two people far apart cannot both fit into a narrow cell
    two = [[0.05, 0.3, 0.1, 0.15, 0.9], [0.85, 0.3, 0.1, 0.15, 0.9]]
    assert face_cut(1.5, 0.5, two) == pytest.approx(0.5, abs=0.05)
    assert face_cut(1.5, 1.4, two) == 0.0
    # the bigger face wins when only one fits
    big_small = [[0.05, 0.3, 0.2, 0.3, 0.9], [0.85, 0.3, 0.05, 0.08, 0.9]]
    c = auto_crop(3000, 2000, 0.5, big_small)
    assert c.cx < 0.5


def test_layout_avoids_cutting_faces():
    from collagen.core.layout import Cell, Layout, assign, score_layout

    # two 3:2 photos; photo 0 shows two people at its left and right edges
    sizes = [(3000, 2000), (3000, 2000)]
    faces = [[[0.02, 0.4, 0.08, 0.15, 0.9], [0.90, 0.4, 0.08, 0.15, 0.9]], []]
    wide, tall = Rect(0, 0, 300, 200), Rect(0, 210, 100, 150)
    req = _request(sizes, faces=faces)
    cells = assign([0, 1], [wide, tall], req)
    assert next(c for c in cells if c.photo == 0).rect == wide
    assert req.face_cut(0, tall.aspect) > 0.3 and req.face_cut(0, wide.aspect) == 0.0
    good = Layout("x", [Cell(wide, 0), Cell(tall, 1)])
    bad = Layout("x", [Cell(wide, 1), Cell(tall, 0)])
    assert score_layout(good, req) < score_layout(bad, req)
    plain = _request(sizes)
    assert score_layout(good, plain) == pytest.approx(score_layout(bad, plain))


def test_project_smart_crop_and_hand_crop(photo_dir):
    from collagen.core.layout import photo_area
    from collagen.core.project import Project, read_infos

    files = scan_folder(photo_dir)
    infos, _ = read_infos(files)
    prj = Project()
    prj.add_photos(files, infos)
    req, paths = prj.layout_request(infos)
    prj.apply_layout(suggest(req, "grid", 0)[0], paths)
    faces = {c.path: [[0.0, 0.0, 0.08, 0.1, 0.9]] for c in prj.cells}  # top left corner
    layout, photos, crops = prj.render_inputs(infos, faces)
    for i, c in enumerate(prj.cells):
        aspect = photo_area(c.rect, 0, "plain").aspect
        expected = prj.crop_for(c.path, aspect, infos[c.path], faces[c.path])
        assert crops.get(i, Crop()) == expected
    moved = [i for i in crops if crops[i].cx < 0.5 or crops[i].cy < 0.5]
    assert moved  # at least one cell is cropped towards the faces

    # a crop set by hand wins; switching smart crop off centres the rest
    p0 = prj.cells[moved[0]].path
    prj.crops[p0] = Crop(1.3, 0.7, 0.6)
    _l, _p, crops = prj.render_inputs(infos, faces)
    assert crops[moved[0]] == Crop(1.3, 0.7, 0.6)
    prj.style.smart_crop = False
    _l, _p, crops = prj.render_inputs(infos, faces)
    assert crops == {moved[0]: Crop(1.3, 0.7, 0.6)}
    req, _ = prj.layout_request(infos, faces)
    assert req.faces is None


def test_trim_photo_layout_render_faces_and_file(tmp_path):
    """Zuschneiden: the section counts as the photo – its aspect for the layout,
    its pixels in the export, faces relative to it – and is saved with the project."""
    from PIL import Image

    from collagen.core.layout import photo_area
    from collagen.core.project import Project, read_infos

    path = tmp_path / "halb.jpg"
    img = Image.new("RGB", (2000, 1000), (220, 30, 30))  # left half red …
    img.paste((30, 30, 220), (1000, 0, 2000, 1000))  # … right half blue
    img.save(path, quality=95)
    infos, _ = read_infos([path])
    prj = Project()
    prj.add_photos([path], infos)
    prj.excluded.clear()
    trim = (0.5, 0.0, 1.0, 1.0)  # the right, blue half: square
    prj.crops[path] = Crop(1.5, 0.3, 0.5)
    prj.set_trim(path, trim)
    assert prj.trims[path] == trim and path not in prj.crops  # the old crop belonged to the whole photo
    info = prj.trimmed(infos[path])
    assert (info.width, info.height, info.full) == (1000, 1000, (2000, 1000)) and info.aspect == 1.0
    assert prj.trimmed(info) is info  # trimming twice changes nothing

    req, paths = prj.layout_request(infos)
    assert req.aspects == [1.0] and req.pixel_sizes == [(1000, 1000)]
    prj.apply_layout(suggest(req, "grid", 0)[0], paths)
    layout, photos, crops = prj.render_inputs(infos)
    assert photos[0].trim == trim
    out = render(prj.profile, layout, photos, crops, prj.style, scale=0.05)
    c = prj.cells[0].rect
    r, g, b = out.convert("RGB").getpixel((int((c.x + c.w * 0.1) * out.width / prj.profile.canvas_width_mm),
                                           int((c.y + c.h / 2) * out.height / prj.profile.canvas_height_mm)))
    assert b > 150 and r < 100  # only blue: the red half is cut away

    # faces: relative to the section; those outside it are gone
    faces = [[0.1, 0.4, 0.1, 0.2, 0.9], [0.7, 0.4, 0.1, 0.2, 0.8]]
    assert prj.trimmed_faces(path, faces) == [[pytest.approx(0.4), 0.4, pytest.approx(0.2), 0.2, 0.8]]
    aspect = photo_area(prj.cells[0].rect, 0, "plain").aspect
    assert prj.crop_for(path, aspect, infos[path], faces) == prj.crop_for(path, aspect, info, faces)

    # saved and loaded; the whole photo again
    file = tmp_path / "p.collagen"
    prj.save(file)
    again = Project.load(file)
    assert again.trims == {path: trim}
    again.set_trim(path, None)
    assert again.trims == {}
    again.set_trim(path, (0.0, 0.0, 1.0, 1.0))  # the whole photo is no trim
    assert again.trims == {}
    again.set_trim(path, (0.2, 0.2, 0.205, 0.9))  # too narrow: ignored
    assert again.trims == {}


def test_face_detection_runs_and_is_cached(tmp_path):
    import numpy as np

    from collagen.core import faces as facemod
    from collagen.core.analysis import AnalysisCache, measure_file

    assert facemod.available()
    assert facemod.detect_faces(np.zeros((300, 400, 3), dtype=np.uint8)) == []
    path = make_photo(tmp_path / "x.jpg")
    cache = AnalysisCache(tmp_path / "a.sqlite")
    m = measure_file(path, cache)
    assert m.faces == []
    m.faces = [[0.1, 0.1, 0.2, 0.2, 0.9]]
    from collagen.core.photos import file_key

    cache.put(file_key(path), m)
    assert measure_file(path, cache).faces == [[0.1, 0.1, 0.2, 0.2, 0.9]]


def test_export_respects_max_file_size(photo_dir, tmp_path):
    files = scan_folder(photo_dir)
    infos = [read_info(f) for f in files]
    profile = Profile("Klein", 80, 80, 150)
    req = LayoutRequest([i.aspect for i in infos], [(i.width, i.height) for i in infos], content_area(profile, Style()))
    lay = suggest(req, "grid")[0]
    free = export(tmp_path / "a.jpg", profile, lay, infos, quality=98)
    assert free.quality == 98 and not free.note
    profile.max_file_mb = free.file_size * 0.7 / 1e6
    limited = export(tmp_path / "b.jpg", profile, lay, infos, quality=98)
    assert limited.file_size <= profile.max_file_mb * 1e6 and limited.quality < 98
    assert "gesenkt" in limited.note and "JPEG-Qualität" in limited.text()
    profile.max_file_mb = 0.001
    tiny = export(tmp_path / "c.jpg", profile, lay, infos)
    assert tiny.quality == 70 and "Achtung" in tiny.note


def test_polaroid_caption_render_and_roundtrip(photo_dir, tmp_path):
    import numpy as np

    from collagen.core.layout import caption_area
    from collagen.core.project import Project, read_infos

    files = scan_folder(photo_dir)
    infos, _ = read_infos(files)
    prj = Project(profile=Profile("Test", 120, 120, 100))
    prj.add_photos(files[:2], infos)
    prj.layout_kind = "polaroid"
    prj.max_angle = 0
    req, paths = prj.layout_request(infos)
    prj.apply_layout(suggest(req, "polaroid", 0)[0], paths)
    path = prj.cells[0].path
    prj.captions[path] = "Ostsee 2026"
    prj.save(tmp_path / "p.collagen")
    loaded = Project.load(tmp_path / "p.collagen")
    assert loaded.captions == {path: "Ostsee 2026"}

    def ink(project):
        lay, photos, crops = project.render_inputs(infos)
        img = np.asarray(render(project.profile, lay, photos, crops, project.style))
        cell = next(c for c in lay.cells if c.caption)
        a = caption_area(cell.rect)
        px = units.mm_to_px_f(1, 100)
        x0, y0 = round((a.x + project.profile.bleed_mm) * px), round((a.y + project.profile.bleed_mm) * px)
        strip = img[y0 : y0 + round(a.h * px), x0 : x0 + round(a.w * px)]
        return int((strip.sum(axis=2) < 300).sum())  # dark ink pixels

    assert ink(loaded) > 50
    loaded.captions[path] = "x"
    small = ink(loaded)
    loaded.captions[path] = "Ein sehr langer Text, der kleiner werden muss"
    assert ink(loaded) > small


def _overlap(a, b):
    ox = min(a.x + a.w, b.x + b.w) - max(a.x, b.x)
    oy = min(a.y + a.h, b.y + b.h) - max(a.y, b.y)
    return ox > 1e-6 and oy > 1e-6


def test_free_regions_around_locked_cells():
    from collagen.core.layout import free_regions

    area = Rect(0, 0, 300, 300)
    regions = free_regions(area, [Rect(-3, -3, 156, 106)], 3)
    assert len(regions) == 2
    centre = free_regions(area, [Rect(97, 97, 106, 106)], 3)
    assert len(centre) == 4
    for rs in (regions, centre):
        for i, a in enumerate(rs):
            assert not _overlap(a, Rect(97, 97, 106, 106)) or rs is regions
            for b in rs[i + 1 :]:
                assert not _overlap(a, b)
    assert free_regions(area, [Rect(-3, -3, 306, 306)], 3) == []


@pytest.mark.parametrize("kind", ["auto", "grid", "mosaic", "hero", "strip", "polaroid"])
def test_locked_cells_keep_their_place(kind):
    sizes = [(3000, 2000), (2000, 3000), (3000, 2000), (3000, 3000), (4000, 2000), (3000, 2000)]
    locked = Rect(0, 0, 150, 100)
    req = _request(sizes, fixed=[(2, locked, 0.0)])
    layouts = suggest(req, kind, seed=1)
    assert layouts
    for lay in layouts:
        assert sorted(c.photo for c in lay.cells) == list(range(6))
        fixed = next(c for c in lay.cells if c.photo == 2)
        assert fixed.rect == locked
        if kind != "polaroid":
            for i, a in enumerate(lay.cells):
                for b in lay.cells[i + 1 :]:
                    assert not _overlap(a.rect, b.rect), (a, b)
        else:
            assert lay.cells[-1] is fixed  # locked cards stay on top


def test_locked_cells_without_room_are_ignored():
    req = _request([(3000, 2000)] * 3, fixed=[(0, Rect(0, 0, 300, 300), 0.0)])
    lay = suggest(req, "grid")[0]
    assert sorted(c.photo for c in lay.cells) == [0, 1, 2]
    assert all(c.rect != Rect(0, 0, 300, 300) for c in lay.cells)


def test_project_locks_follow_the_place(photo_dir, tmp_path):
    from collagen.core.project import Project, read_infos

    files = scan_folder(photo_dir)
    infos, _ = read_infos(files)
    prj = Project()
    prj.add_photos(files, infos)
    req, paths = prj.layout_request(infos)
    prj.apply_layout(suggest(req, "mosaic")[0], paths)
    a, b = prj.cells[0].path, prj.cells[1].path
    rect0 = prj.cells[0].rect
    prj.locked.add(a)
    prj.swap_cells(0, 1)
    assert prj.locked == {b}  # the photo now in the locked place is locked
    prj.save(tmp_path / "p.collagen")
    loaded = Project.load(tmp_path / "p.collagen")
    assert loaded.locked == {b}
    # a new layout keeps the locked cell; removing its photo drops the lock
    loaded.seed = 3
    loaded.relayout(infos)
    cell = next(c for c in loaded.cells if c.path == b)
    assert cell.rect.to_list() == pytest.approx(rect0.to_list(), abs=1e-3)
    loaded.excluded.add(b)
    loaded.relayout(infos)
    assert loaded.locked == set() and len(loaded.cells) == 4


# ---------------------------------------------------------------- shared calendar pool, pre-selection
def test_calendar_shared_pool_roundtrip(photo_dir, tmp_path):
    from collagen.core.calendar import Calendar, build_calendar
    from collagen.core.project import Project, read_infos

    files = scan_folder(photo_dir)
    infos, _ = read_infos(files)
    cal = Calendar.from_template(Project())
    cal.shared_folders = [photo_dir]
    cal.add_shared(files, infos)
    assert all(len(p.photos) == 5 and p.excluded == set(files) for p in cal.pages)
    # use one photo on March; the others stay offered everywhere
    cal.pages[3].excluded.discard(files[0])
    cal.pages[3].relayout(infos)
    assert cal.used_on() == {files[0]: [3]}

    path = tmp_path / "k.collagen"
    cal.save(path)
    d = __import__("json").loads(path.read_text())
    assert len(d["shared"]) == 5 and d["pages"][1]["photos"] == []  # implied by the shared pool
    assert len(d["pages"][3]["photos"]) == 1
    back = Calendar.from_dict(d, base=tmp_path)
    assert back.shared == files and back.shared_folders == [photo_dir]
    assert all(set(p.photos) == set(files) for p in back.pages)
    assert back.pages[3].active_photos() == [files[0]] and back.pages[1].active_photos() == []

    # removing from the shared pool keeps the photo where it is used
    back.remove_shared(files[:2])
    assert files[0] in back.pages[3].photos and files[0] not in back.pages[1].photos
    assert files[1] not in back.pages[3].photos

    imp = build_calendar(photo_dir, "shared", Project())
    assert imp.calendar.shared_folders == [photo_dir] and len(imp.calendar.shared) == 5
    assert all(len(p.photos) == 5 and not p.active_photos() for p in imp.calendar.pages)
    assert imp.found == {0: 5}


def _quality(score, group=None, best=True, blurry=False, phash="0" * 16):
    from collagen.core.analysis import Metrics, Quality

    return Quality(Metrics(100, 0, 0, 120, 50, phash), score, blurry=blurry, group=group, best_in_group=best)


def test_auto_select_spreads_and_skips():
    from datetime import datetime, timedelta

    from collagen.core.photos import PhotoInfo
    from collagen.core.selection import auto_select, average_size_cm, similar_photos, suggested_count

    t0 = datetime(2026, 7, 1, 9)
    paths = [Path(f"/x/{i:02d}.jpg") for i in range(30)]
    # 20 photos in the first hour, then 10 over the rest of the day
    times = [t0 + timedelta(minutes=3 * i) for i in range(20)] + [t0 + timedelta(hours=2 + i) for i in range(10)]
    infos = {p: PhotoInfo(p, 4000, 3000, t, 0.0, 1) for p, t in zip(paths, times)}
    ratings = {p: _quality(50 + i % 7) for i, p in enumerate(paths)}
    ratings[paths[3]] = _quality(99, blurry=True)
    ratings[paths[25]] = _quality(90, group=1, best=False)
    ratings[paths[26]] = _quality(80, group=1, best=True)

    sel = auto_select(paths, infos, ratings, 10)
    assert len(sel) == 10 and sel == sorted(sel)
    assert paths[3] not in sel and paths[25] not in sel
    assert sum(1 for p in sel if paths.index(p) >= 20) >= 3  # the afternoon is represented
    keep = auto_select(paths, infos, ratings, 4, keep={paths[25]})
    assert paths[25] in keep and len(keep) == 4
    # too few good photos: the reserve fills up, unflagged first
    few = auto_select(paths[:5], infos, {**ratings, paths[0]: _quality(10, blurry=True)}, 5)
    assert len(few) == 5
    assert auto_select(paths, infos, {}, 6, spread=False) and len(auto_select(paths, infos, {}, 6)) == 6

    # replacement candidates: same series first, then near in time
    sim = similar_photos(paths[26], paths, infos, ratings)
    assert sim[0] == paths[25] and paths[26] not in sim
    assert 5 <= suggested_count(305.49, 316.24) <= 20
    assert average_size_cm(300, 300, 9) == pytest.approx(10)


# ---------------------------------------------------------------- custom shapes, deco, test print
def test_custom_shape_from_png_and_svg(tmp_path):
    from PIL import ImageDraw

    from collagen.core.layout import LayoutRequest
    from collagen.core.shapes import ShapeSpec, check_custom, shape_aspect, unit_shape

    # transparent PNG: a wide ellipse
    png = tmp_path / "ei.png"
    im = Image.new("RGBA", (400, 200), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse([10, 10, 390, 190], fill=(200, 0, 0, 255))
    im.save(png)
    spec = ShapeSpec("custom", "", str(png))
    assert check_custom(png) is None
    rings, aspect = unit_shape(spec)
    assert aspect == pytest.approx(380 / 180, rel=0.03) and len(rings) == 1
    # opaque: dark shape on white, with a hole (ring)
    jpg = tmp_path / "ring.png"
    im = Image.new("RGB", (300, 300), "white")
    d = ImageDraw.Draw(im)
    d.ellipse([20, 20, 280, 280], fill="black")
    d.ellipse([110, 110, 190, 190], fill="white")
    im.save(jpg)
    rings, aspect = unit_shape(ShapeSpec("custom", "", str(jpg)))
    assert len(rings) == 2 and aspect == pytest.approx(1.0, rel=0.05)
    # SVG via Qt
    svg = tmp_path / "dreieck.svg"
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 50">'
                   '<polygon points="0,50 50,0 100,50" fill="black"/></svg>')
    pytest.importorskip("PySide6.QtSvg")
    assert check_custom(svg) is None
    assert shape_aspect(ShapeSpec("custom", "", str(svg))) == pytest.approx(2.0, rel=0.05)
    # unusable files: a message, and a missing file falls back to a circle
    blank = tmp_path / "leer.png"
    Image.new("RGB", (50, 50), "white").save(blank)
    assert check_custom(blank)
    assert unit_shape(ShapeSpec("custom", "", str(tmp_path / "fehlt.png")))[1] == pytest.approx(1.0, rel=0.05)
    assert ShapeSpec.from_dict(spec.to_dict()) == spec and "ei" in spec.label


def test_deco_rendered_and_deterministic(photo_dir):
    from collagen.core.deco import deco_for
    from collagen.core.layout import Cell, Layout, Rect
    from collagen.core.photos import read_info
    from collagen.core.render import Style, render

    a = deco_for(80, 60, "tape", "x.jpg", 3)
    assert a == deco_for(80, 60, "tape", "x.jpg", 3) and a
    assert deco_for(80, 60, "none", "x.jpg", 3) == []
    assert all(type(i).__name__ == "Pin" for i in deco_for(80, 60, "pin", "x.jpg", 1))
    prf = Profile("t", 120, 100, 300)
    info = read_info(sorted(photo_dir.iterdir())[0])
    lay = Layout("custom", [Cell(Rect(20, 30, 80, 60), 0, 4.0)])
    plain = render(prf, lay, [info], style=Style(), scale=0.25)
    taped = render(prf, lay, [info], style=Style(deco="tape"), scale=0.25)
    pinned = render(prf, lay, [info], style=Style(deco="pin"), scale=0.25)
    import numpy as np

    diff = np.abs(np.asarray(taped, dtype=int) - np.asarray(plain, dtype=int)).sum(axis=2)
    ys, _xs = np.nonzero(diff > 30)
    assert len(ys) > 50 and ys.min() < (30 / 25.4 * 75)  # the tape sticks out above the photo
    assert np.abs(np.asarray(pinned, dtype=int) - np.asarray(plain, dtype=int)).sum() > 0
    assert Style.from_dict(Style(deco="mixed").to_dict()).deco == "mixed"


def test_proof_sheet_pdf(photo_dir, tmp_path):
    from collagen.core.layout import Cell, Layout, Rect
    from collagen.core.photos import read_info
    from collagen.core.render import proof_region, proof_sheet

    prf = lidl_a3_portrait()
    r = proof_region(prf, (300, 10))  # clamped into the page
    assert r.x + r.w == pytest.approx(prf.width_mm) and r.y == 0 and r.w <= 186 and r.h <= 257
    small = Profile("klein", 100, 80, 150)
    assert proof_region(small, (50, 40)).w == pytest.approx(100)
    info = read_info(sorted(photo_dir.iterdir())[0])
    out = tmp_path / "probe.pdf"
    got = proof_sheet(out, small, Layout("custom", [Cell(Rect(10, 10, 60, 40), 0)]), [info], center=(50, 40))
    assert got.w == pytest.approx(100)
    data = out.read_bytes()
    assert data.startswith(b"%PDF")
    import re

    box = re.search(rb"/MediaBox \[ ?0 0 ([\d.]+) ([\d.]+) ?\]", data)
    assert box and float(box.group(1)) == pytest.approx(595.3, abs=1) and float(box.group(2)) == pytest.approx(841.9, abs=1)


def test_restack_cells():
    from collagen.core.layout import Rect
    from collagen.core.project import Project, ProjectCell

    prj = Project()
    prj.cells = [ProjectCell(Rect(i, 0, 10, 10), Path(f"/{i}.jpg"), 0.0) for i in range(3)]
    assert prj.restack(0, True) == 2 and [c.path.name for c in prj.cells] == ["1.jpg", "2.jpg", "0.jpg"]
    assert prj.restack(2, False) == 0 and prj.cells[0].path.name == "0.jpg"


# ---------------------------------------------------------------- corrections, style templates, palette
def test_adjust_filters_and_combine():
    import numpy as np

    from collagen.core.adjust import FILTERS, Adjust, apply_adjust

    rng = np.random.default_rng(1)
    arr = (rng.random((60, 80, 3)) * 200 + 20).astype(np.uint8)
    arr[..., 0] = np.clip(arr[..., 0].astype(int) + 40, 0, 255)  # reddish cast
    img = Image.fromarray(arr, "RGB")
    assert apply_adjust(img, Adjust()) is img and apply_adjust(img, None) is img
    a = lambda im: np.asarray(im, dtype=float)  # noqa: E731
    assert a(apply_adjust(img, Adjust(brightness=50))).mean() > a(img).mean() + 5
    assert a(apply_adjust(img, Adjust(brightness=-50))).mean() < a(img).mean() - 5
    assert a(apply_adjust(img, Adjust(contrast=60))).std() > a(img).std()
    bw = a(apply_adjust(img, Adjust(filter="bw")))
    assert np.abs(bw[..., 0] - bw[..., 2]).max() < 1.01
    sat0 = a(apply_adjust(img, Adjust(saturation=-100)))
    assert np.abs(sat0[..., 0] - sat0[..., 1]).max() < 1.01
    warm = a(apply_adjust(img, Adjust(warmth=80)))
    assert warm[..., 0].mean() > a(img)[..., 0].mean() and warm[..., 2].mean() < a(img)[..., 2].mean()
    auto = a(apply_adjust(img, Adjust(auto=True)))
    assert abs(auto[..., 0].mean() - auto[..., 2].mean()) < abs(a(img)[..., 0].mean() - a(img)[..., 2].mean())
    half = a(apply_adjust(img, Adjust(filter="sepia", amount=50)))
    full = a(apply_adjust(img, Adjust(filter="sepia")))
    assert np.abs(half - a(img)).mean() < np.abs(full - a(img)).mean()
    for name in FILTERS:
        assert apply_adjust(img, Adjust(filter=name)).size == img.size
    # style-wide plus per photo
    base = Adjust(brightness=20, filter="vintage")
    assert base.combine(None) is base and Adjust().combine(Adjust(contrast=5)) == Adjust(contrast=5)
    c = base.combine(Adjust(brightness=90, warmth=10))
    assert c.brightness == 100 and c.warmth == 10 and c.filter == "vintage"
    assert base.combine(Adjust(filter="bw")).filter == "bw"
    assert Adjust.from_dict(c.to_dict()) == c and Adjust.from_dict({"filter": "gibtsnicht"}).filter == "none"
    assert "Vintage" in base.describe() and Adjust().describe() == "keine"


def test_adjust_in_export_and_project_roundtrip(photo_dir, tmp_path):
    import numpy as np

    from collagen.core.adjust import Adjust
    from collagen.core.project import Project, read_infos
    from collagen.core.render import Style, render

    files = scan_folder(photo_dir)[:2]
    infos, _ = read_infos(files)
    prj = Project(profile=Profile("t", 100, 60, 100))
    prj.add_photos(files, infos)
    prj.relayout(infos)
    prj.style.adjust = Adjust(filter="bw")
    prj.adjusts[files[0]] = Adjust(filter="sepia")
    lay, photos, crops = prj.render_inputs(infos)
    adj = {photos[c.photo].path: c.adjust for c in lay.cells}
    assert adj[files[0]].filter == "sepia" and adj[files[1]].filter == "bw"
    img = np.asarray(render(prj.profile, lay, photos, crops, prj.style, scale=0.5), dtype=int)
    cell = next(c for c in lay.cells if photos[c.photo].path == files[1])
    k = 0.5 * 100 / 25.4
    x, y = int((cell.rect.x + cell.rect.w / 2) * k), int((cell.rect.y + cell.rect.h / 2) * k)
    r, g, b = img[y, x]
    assert abs(r - g) <= 2 and abs(g - b) <= 2  # black and white
    back = Project.from_dict(prj.to_dict(tmp_path), base=tmp_path)
    assert back.style.adjust == Adjust(filter="bw") and back.adjusts == {files[0]: Adjust(filter="sepia")}
    assert Style.from_dict({"gap_mm": 2.0, "unbekannt": 1}).gap_mm == 2.0  # unknown keys of newer files


def test_style_templates(tmp_path):
    from collagen.core.render import Background, Style
    from collagen.core.styles import StyleStore, apply_template, builtin_styles

    store = StyleStore(tmp_path / "stile")
    names = [n for n, _s, _b in store.list()]
    assert names[: len(builtin_styles())] == [n for n, _s in builtin_styles()] and "Vintage-Album" in names
    mine = Style(gap_mm=7.0, deco="pin", background=Background("gradient", "#112233", "#445566", 45.0, blur_photo=3))
    store.save("Mein Stil", mine)
    got = store.get("Mein Stil")
    assert got.gap_mm == 7.0 and got.deco == "pin" and got.background.color2 == "#445566"
    assert got.background.blur_photo == 0
    assert ("Mein Stil", got, False) in store.list()
    with pytest.raises(ValueError):
        store.save("Klassisch weiß", mine)
    applied = apply_template(Style(smart_crop=False), store.get("Vintage-Album"))
    assert applied.adjust.filter == "vintage" and applied.smart_crop is False
    assert applied.background is not store.get("Vintage-Album").background
    assert store.delete("Mein Stil") and store.get("Mein Stil") is None


def test_palette_from_photos():
    import numpy as np

    from collagen.core.palette import SEASON, accent_color, dominant_colors, mix, suggestions

    blue = np.zeros((40, 40, 3), np.uint8)
    blue[:] = (30, 90, 200)
    grey = np.full((40, 40, 3), 128, np.uint8)
    cols = dominant_colors([blue, grey, grey], k=3)
    assert len(cols) <= 3 and abs(sum(c[1] for c in cols) - 1) < 1e-6
    acc = accent_color(cols)
    assert acc is not None and int(acc[5:7], 16) > 150  # the blue
    sug = suggestions(cols)
    assert len(sug["background"]) >= 2 and len(sug["gradient"]) == 2 and sug["frame"][0] == "#ffffff"
    assert all(len(c) == 7 and c.startswith("#") for c in sug["background"] + sug["frame"])
    assert mix("#000000", "#ffffff", 0.5) == "#808080" and len(SEASON) == 13
    assert suggestions([]) == {"background": [], "frame": [], "gradient": []}


def test_move_cell_in_row():
    from collagen.core.project import Project, ProjectCell

    prj = Project()
    # like the bottom row of a mosaic: wide night shot, two portraits; a full-width photo above
    prj.cells = [
        ProjectCell(Rect(0, 0, 200, 100), Path("top.jpg")),
        ProjectCell(Rect(0, 103, 120, 80), Path("night.jpg")),
        ProjectCell(Rect(123, 103, 37, 80), Path("girl.jpg")),
        ProjectCell(Rect(163, 103, 37, 80), Path("bike.jpg")),
    ]
    assert prj.shared_line(3, 1) == (False, [1, 2, 3])
    assert prj.shared_line(0, 1) is None  # different rows
    assert prj.move_plan(3, 2, True) is None  # already there
    assert prj.move_cell(3, 1, after=False)
    by = {c.path.name: c.rect.to_list() for c in prj.cells}
    assert by["bike.jpg"] == pytest.approx([0, 103, 37, 80])
    assert by["night.jpg"] == pytest.approx([40, 103, 120, 80])
    assert by["girl.jpg"] == pytest.approx([163, 103, 37, 80])
    assert by["top.jpg"] == pytest.approx([0, 0, 200, 100])
    # a column works the same way
    prj.cells = [
        ProjectCell(Rect(0, 0, 50, 30), Path("a.jpg")),
        ProjectCell(Rect(0, 33, 50, 60), Path("b.jpg")),
    ]
    assert prj.move_cell(1, 0, after=False)
    assert [v for c in prj.cells for v in c.rect.to_list()] == pytest.approx([0, 63, 50, 30, 0, 0, 50, 60])


def test_move_cell_needs_a_free_stretch():
    from collagen.core.project import Project, ProjectCell

    prj = Project()
    # same band, but a tall cell stands between them: no reordering across it
    prj.cells = [
        ProjectCell(Rect(0, 0, 40, 40), Path("a.jpg")),
        ProjectCell(Rect(43, 0, 40, 83), Path("tall.jpg")),
        ProjectCell(Rect(86, 0, 40, 40), Path("b.jpg")),
    ]
    assert prj.shared_line(0, 2) is None
    assert not prj.move_cell(2, 0, after=False)
    # rotated cells (free arrangement) do not form rows
    prj.cells = [
        ProjectCell(Rect(0, 0, 40, 40), Path("a.jpg"), angle=5.0),
        ProjectCell(Rect(43, 0, 40, 40), Path("b.jpg")),
    ]
    assert prj.shared_line(1, 0) is None
