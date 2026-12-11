from __future__ import annotations

import os

import pytest

from conftest import make_photo

from collagen.core import archive as arc
from collagen.core import places
from collagen.core.places import Place


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.setenv("COLLAGEN_MODELLE", str(tmp_path / "keine-modelle"))
    monkeypatch.delenv("COLLAGEN_KEIN_ARCHIV", raising=False)
    arc.forget_archives()
    yield
    arc.forget_archives()


DRESDEN = (51.0519, 13.7416)  # Frauenkirche
BLASEWITZ = (51.053, 13.80)
RADEBEUL = (51.105, 13.66)
HERZO = (49.568, 10.886)
ROM = (41.8902, 12.4922)  # Kolosseum


def test_gps_from_exif(tmp_path):
    p = tmp_path / "a.jpg"
    make_photo(p, (320, 240), gps=(-33.8568, 151.2153))
    lat, lon = places.read_gps(p)
    assert lat == pytest.approx(-33.8568, abs=1e-4) and lon == pytest.approx(151.2153, abs=1e-4)
    make_photo(tmp_path / "b.jpg", (320, 240))
    assert places.read_gps(tmp_path / "b.jpg") is None
    assert places.read_gps(tmp_path / "fehlt.jpg") is None
    assert places.gps_from_exif({1: "N", 2: (0, 0, 0), 3: "E", 4: (0, 0, 0)}) is None  # no fix


def test_places_from_the_directory():
    g = places.gazetteer()
    p = g.place_of(*DRESDEN)
    assert (p.gemeinde, p.land, p.staat) == ("Dresden", "Sachsen", "Deutschland")
    assert g.place_of(*BLASEWITZ).ort == "Blasewitz" and g.place_of(*BLASEWITZ).gemeinde == "Dresden"
    assert g.place_of(*RADEBEUL).kreis == "Landkreis Meißen"
    assert g.place_of(48.1374, 11.5755).ort == "München"  # German names, not "Munich"
    rom = g.place_of(*ROM)
    assert (rom.ort, rom.staat) == ("Rom", "Italien") and rom.label() == "Rom, Latium, Italien"
    assert g.place_of(0.0, -30.0) is None  # middle of the Atlantic
    assert Place.from_key(p.key()) == p and Place.from_key("") == Place()


def test_split_query():
    g = places.gazetteer()
    idx = places.index({"a.jpg": g.place_of(*DRESDEN).key(), "b.jpg": g.place_of(*BLASEWITZ).key(),
                        "c.jpg": g.place_of(*RADEBEUL).key(), "d.jpg": g.place_of(*HERZO).key()})
    assert places.split_query("Dresden", idx) == ("Dresden", "", {"a.jpg", "b.jpg"})
    assert places.split_query("dresden", idx)[2] == {"a.jpg", "b.jpg"}
    assert places.split_query("Kuchen in Dresden", idx) == ("Dresden", "Kuchen", {"a.jpg", "b.jpg"})
    assert places.split_query("Blasewitz", idx)[2] == {"b.jpg"}
    assert places.split_query("Sachsen", idx)[2] == {"a.jpg", "b.jpg", "c.jpg"}
    assert places.split_query("Landkreis Meißen", idx)[2] == {"c.jpg"}
    assert places.split_query("Meissen", idx)[2] == {"c.jpg"}  # ß/ss do not matter
    assert places.split_query("Sonnenuntergang", idx) is None
    assert places.split_query("Rom", idx) is None  # no photos from there


def test_analyser_reads_places_once(tmp_path, monkeypatch):
    from collagen.core.archive import ArchiveAnalyzer, open_archive

    root = tmp_path / "Fotos"
    d = root / "2026" / "26-05-01 Reise"
    d.mkdir(parents=True)
    for i, pos in enumerate([DRESDEN, BLASEWITZ, HERZO, None]):
        make_photo(d / f"IMG_{i}.jpg", (800, 600), (40 * i, 120, 200), gps=pos)

    def run():
        an = ArchiveAnalyzer(root, ["2026"], workers=2, log=lambda _m: None, ai=False)
        try:
            return an.run()
        finally:
            an.close()

    assert run().located == 4
    arch = open_archive(root)
    found = arch.places(["2026/26-05-01 Reise"])
    assert set(found) == {f"2026/26-05-01 Reise/IMG_{i}.jpg" for i in range(3)}  # the photo without GPS: none
    assert Place.from_key(found["2026/26-05-01 Reise/IMG_1.jpg"]).ort == "Blasewitz"
    assert arch.place_count() == 3

    # the next run reads nothing again; a new place directory only assigns again
    monkeypatch.setattr(places, "read_gps", lambda _p: pytest.fail("read again"))
    assert run().located == 0
    monkeypatch.setattr(places, "GEO_VERSION", places.GEO_VERSION + 1)
    assert run().located == 0
    assert arch.refresh(force=True) and arch.place_count() == 3

    # choose: only the photos taken at the place
    rels = set(places.split_query("Dresden", places.index(found))[2])
    ch = arch.choose(arch.folder_entries("2026/26-05-01 Reise"), 10, only=rels)
    assert {e.rel for e in ch.entries} == rels and len(rels) == 2


def test_cli_search_by_place(tmp_path, capsys):
    from collagen.archive_cli import main
    from collagen.core.archive import ArchiveAnalyzer

    root = tmp_path / "Fotos"
    d = root / "2026" / "26-05-01 Reise"
    d.mkdir(parents=True)
    make_photo(d / "IMG_0.jpg", (800, 600), gps=DRESDEN)
    make_photo(d / "IMG_1.jpg", (800, 600), gps=HERZO)
    an = ArchiveAnalyzer(root, ["2026"], workers=1, log=lambda _m: None, ai=False)
    an.run()
    an.close()
    assert main(["suchen", str(root), "Dresden"]) == 0
    out = capsys.readouterr()
    assert out.out.strip() == "2026/26-05-01 Reise/IMG_0.jpg" and "Ort: Dresden" in out.err
    assert main(["status", str(root)]) == 0
    assert "mit Ortsangabe: 2" in capsys.readouterr().out


def test_fold_ignores_case_accents_and_sharp_s():
    assert places.fold("Straße im März") == "strasse im marz"
    assert places.fold("26-07 Radtour") == "26-07 radtour"  # hyphens stay (folder filter)
    assert places.normalise("Klein-Zschachwitz") == "klein zschachwitz"
