from __future__ import annotations

import hashlib
import io
import json
import os
import struct

import numpy as np
import pytest

from collagen.core import archive as arc
from collagen.core import search


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.delenv("COLLAGEN_KEIN_ARCHIV", raising=False)
    if "real_model" not in os.environ.get("PYTEST_CURRENT_TEST", ""):
        monkeypatch.setenv("COLLAGEN_MODELLE", str(tmp_path / "keine-modelle"))
    arc.forget_archives()
    yield
    arc.forget_archives()


class FakeEncoder:
    """Words -> fixed directions: 'trabi' is axis 0, 'see' axis 1; 'etwas' a mix."""

    def __init__(self):
        self.neutral = self._unit([0.2, 0.2, 1.0])

    @staticmethod
    def _unit(v):
        e = np.zeros(512, dtype=np.float32)
        e[:len(v)] = v
        return e / np.linalg.norm(e)

    def query(self, text):
        return self._unit([1.0, 0.0, 0.3] if "trabi" in text.lower() else [0.0, 1.0, 0.3])


def test_relevance_subtracts_the_neutral_text():
    enc = FakeEncoder()
    emb = {"trabi.jpg": enc._unit([0.9, 0.1, 0.5]), "see.jpg": enc._unit([0.1, 0.9, 0.5]),
           "alles.jpg": enc._unit([0.3, 0.3, 1.0])}  # resembles everything a little
    rel = search.relevance(enc, "Trabi", emb)
    assert max(rel, key=rel.get) == "trabi.jpg"
    assert rel["trabi.jpg"] > search.level("eng").minimum > rel["alles.jpg"]
    assert search.relevance(enc, "Trabi", {}) == {}
    assert search.relevance(enc, "  ", emb) == {}
    assert search.level("unbekannt") == search.level("normal")

    # example photos: no text model needed; with a text both count
    ex = search.example_vector([emb["see.jpg"], None])
    rel = search.relevance(None, "", emb, ex)
    assert max(rel, key=rel.get) == "see.jpg" and rel["see.jpg"] == pytest.approx(
        (1 - search.IMAGE_BASE) / (search.IMAGE_UNIT - search.IMAGE_BASE), abs=1e-4)
    both = search.relevance(enc, "Trabi", emb, ex)
    text = search.relevance(enc, "Trabi", emb)
    assert both["see.jpg"] == pytest.approx((text["see.jpg"] + rel["see.jpg"]) / 2)
    assert search.example_vector([None]) is None


def test_cutoff_follows_the_best_matches():
    # a car meeting: every car resembles "Mercedes" a little, the Mercedes much more
    rel = {f"auto{i}.jpg": 1.5 for i in range(40)}
    rel.update({f"mercedes{i}.jpg": 5.0 for i in range(6)})
    assert search.cutoff(rel, "weit") == search.level("weit").minimum
    assert search.cutoff(rel, "normal") == pytest.approx(5.0 - 2.1)
    assert {r for r, v in rel.items() if v >= search.cutoff(rel, "normal")} == {f"mercedes{i}.jpg" for i in range(6)}
    # the example photos themselves are not "best matches"
    assert search.cutoff(rel, "normal", exclude={f"mercedes{i}.jpg" for i in range(6)}) == 1.0
    # few matches: the fixed minimum decides
    assert search.cutoff({"a": 3.0, "b": 0.2}, "normal") == 1.0
    assert search.cutoff({}, "eng") == search.level("eng").minimum


def test_download_checks_every_file(tmp_path, monkeypatch):
    payload = {f.source: f"inhalt {f.name}".encode() for f in search.FILES}
    files = [search.ModelFile(f.name, f.source, hashlib.sha256(payload[f.source]).hexdigest(), len(payload[f.source]))
             for f in search.FILES]
    monkeypatch.setattr(search, "FILES", files)
    monkeypatch.setattr(search, "DOWNLOAD_SIZE", sum(f.size for f in files))
    asked = []

    def opener(url, timeout):
        asked.append(url)
        assert search.REVISION in url  # pinned version
        return io.BytesIO(payload[url.split(search.REVISION + "/", 1)[1]])

    seen = []
    search.download(tmp_path, lambda d, t: seen.append((d, t)), opener=opener)
    assert search.model_ready(tmp_path) and len(asked) == 3
    assert seen[-1][0] == seen[-1][1]
    search.download(tmp_path, opener=lambda *_a, **_k: pytest.fail("already there"))

    # a damaged download leaves nothing behind
    for f in files:
        (tmp_path / f.name).unlink()
    payload[files[0].source] = b"kaputt"
    with pytest.raises(OSError, match="Prüfsumme"):
        search.download(tmp_path, opener=opener)
    assert not any(tmp_path.iterdir())
    with pytest.raises(search.DownloadCancelled):
        search.download(tmp_path, cancelled=lambda: True, opener=opener)
    assert not any(tmp_path.iterdir())


def test_read_dense(tmp_path):
    w = np.arange(6, dtype="<f4").reshape(2, 3)
    header = json.dumps({"__metadata__": {}, "linear.weight": {"dtype": "F32", "shape": [2, 3],
                                                                "data_offsets": [0, w.nbytes]}}).encode()
    p = tmp_path / "d.safetensors"
    p.write_bytes(struct.pack("<Q", len(header)) + header + w.tobytes())
    assert np.array_equal(search._read_dense(p), w)


def test_choose_with_search(tmp_path):
    from test_archive import _entry, _run, _tree

    from collagen.core.archive import open_archive

    root = _tree(tmp_path / "Fotos")
    _run(root)
    arch = open_archive(root)
    es = [_entry("a/1.jpg", 6.5), _entry("a/2.jpg", 5.0), _entry("a/3.jpg", 4.0, junk=0.9),
          _entry("a/4.jpg", 7.0), _entry("a/5.jpg", 6.0)]
    rel = {"a/1.jpg": 0.01, "a/2.jpg": 0.05, "a/3.jpg": 0.04, "a/4.jpg": 0.03}  # a/5 has no embedding
    arch.set_favourite("a/1.jpg", 1)
    ch = arch.choose(es, 10, relevance=rel, min_relevance=0.02)
    # most relevant first; the screenshot-like photo counts too, the weak favourite does not
    assert [e.rel for e in ch.entries] == ["a/2.jpg", "a/3.jpg", "a/4.jpg"]
    assert ch.matching == 3 and ch.unsearched == 1
    assert [e.rel for e in arch.choose(es, 2, relevance=rel, min_relevance=0.02).entries] == ["a/2.jpg", "a/3.jpg"]
    # combined with the other filters
    ch = arch.choose(es, 10, min_grade=4.5, relevance=rel, min_relevance=0.02)
    assert [e.rel for e in ch.entries] == ["a/2.jpg", "a/4.jpg"]
    arch.set_favourite("a/2.jpg", -1)
    assert "a/2.jpg" not in [e.rel for e in arch.choose(es, 10, relevance=rel).entries]


def test_real_model_finds_german_words(tmp_path):
    """Only where the models are installed: German text against real CLIP image embeddings."""
    from collagen.core import ai

    if not search.model_ready() or not ai.available() or search.missing_packages():
        pytest.skip("Suchmodell oder CLIP-Bildmodell nicht installiert")
    from PIL import Image, ImageDraw

    rater = ai.Rater()
    img = Image.new("RGB", (400, 300), (250, 250, 250))
    d = ImageDraw.Draw(img)
    for i in range(12):
        d.text((10, 10 + 22 * i), "Rechnung Nr. 4711  Summe 23,40 EUR  MwSt 19 %", fill=(0, 0, 0))
    sky = Image.new("RGB", (400, 300), (40, 110, 220))
    ImageDraw.Draw(sky).rectangle((0, 200, 400, 300), fill=(30, 140, 40))
    emb = {"text.jpg": rater.embed(img), "himmel.jpg": rater.embed(sky)}
    enc = search.get_encoder()
    for text, want in (("Rechnung", "text.jpg"), ("blauer Himmel über einer Wiese", "himmel.jpg")):
        rel = search.relevance(enc, text, emb)
        assert max(rel, key=rel.get) == want, (text, rel)
