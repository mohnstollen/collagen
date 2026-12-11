"""Where a photo was taken: GPS position from the EXIF data -> place names.

The place directory ``data/orte.npz`` comes from GeoNames (CC BY 4.0, built with
``tools/make_places.py``): in Germany every village and district of a town with
municipality, district and state, elsewhere every place with at least 1000
inhabitants with region and country, German names where there are any. No
internet needed; the NAS assigns the places, the laptop searches them.
"""

from __future__ import annotations

import math
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

DATA = Path(__file__).resolve().parents[1] / "data" / "orte.npz"
GEO_VERSION = 1  # raise when the place directory or the assignment changes (no file is read again)
CELL = 0.25  # degrees; grid of the nearest-place lookup
MAX_KM_DE = 8.0  # a German village further away is not "the place" of the photo any more
MAX_KM = 30.0  # abroad only places >= 1000 inhabitants: allow more
LEVELS = ("ort", "gemeinde", "kreis", "land", "staat")
EXIF_GPS = 0x8825
PREFIXES = ("Landkreis ", "Kreisfreie Stadt ", "Stadtkreis ", "Kreis ", "Regionalverband ", "Provinz ",
            "Département ", "Bundesland ", "Metropolitanstadt ", "Region ", "Bezirk ")


def read_gps(path: Path) -> tuple[float, float] | None:
    """(latitude, longitude) from the EXIF data, without decoding the photo."""
    try:
        with Image.open(path) as im:
            gps = im.getexif().get_ifd(EXIF_GPS)
    except Exception:  # noqa: BLE001 - unreadable or exotic files simply have no position
        return None
    return gps_from_exif(gps)


def gps_from_exif(gps) -> tuple[float, float] | None:
    try:
        lat = _degrees(gps[2], gps.get(1, "N"))
        lon = _degrees(gps[4], gps.get(3, "E"))
    except (KeyError, TypeError, ValueError, ZeroDivisionError, IndexError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (abs(lat) < 1e-6 and abs(lon) < 1e-6):
        return None  # 0/0: a camera without fix
    return lat, lon


def _degrees(dms, ref) -> float:
    d, m, s = (float(x) for x in dms)
    v = d + m / 60 + s / 3600
    if isinstance(ref, bytes):
        ref = ref.decode("ascii", "ignore")
    return -v if str(ref).strip().upper() in ("S", "W") else v


@dataclass(frozen=True)
class Place:
    ort: str = ""  # village, town or district of a town
    gemeinde: str = ""  # municipality (Germany)
    kreis: str = ""  # district / province
    land: str = ""  # state / region
    staat: str = ""  # country

    def key(self) -> str:
        """Stored in the archive: the names joined with "|"."""
        return "|".join(getattr(self, k) for k in LEVELS)

    @staticmethod
    def from_key(key: str) -> "Place":
        parts = (key or "").split("|")
        return Place(*(parts + [""] * 5)[:5])

    def label(self) -> str:
        """Short text for people: "Blasewitz, Dresden" or "Florenz, Toskana, Italien"."""
        out: list[str] = []
        for v in (self.ort, self.gemeinde, self.land if self.staat != "Deutschland" else "", self.staat
                  if self.staat != "Deutschland" else ""):
            if v and v not in out:
                out.append(v)
        return ", ".join(out)


class Gazetteer:
    def __init__(self, path: Path = DATA):
        d = np.load(path)
        self.lat = d["lat"].astype(np.float64)
        self.lon = d["lon"].astype(np.float64)
        self.place = d["place"]
        self.region = d["region"]
        self.reg = d["reg"]
        self.names = bytes(d["names"]).decode("utf-8").split("\n")
        self._de = self.names.index("Deutschland") if "Deutschland" in self.names else -1
        cells: dict[tuple[int, int], list[int]] = {}
        for i, key in enumerate(zip(np.floor(self.lat / CELL).astype(int), np.floor(self.lon / CELL).astype(int))):
            cells.setdefault(key, []).append(i)
        self.cells = {k: np.array(v, dtype=np.int32) for k, v in cells.items()}

    def _name(self, i: int) -> str:
        return self.names[i] if i >= 0 else ""

    def nearest(self, lat: float, lon: float) -> tuple[int, float] | None:
        """Index of the nearest place and its distance in km (searching about 25–50 km around)."""
        cy, cx = math.floor(lat / CELL), math.floor(lon / CELL)
        idx = [self.cells[k] for k in ((cy + dy, cx + dx) for dy in (-1, 0, 1) for dx in (-1, 0, 1))
               if k in self.cells]
        if not idx:
            return None
        cand = np.concatenate(idx)
        dlat = np.radians(self.lat[cand] - lat)
        dlon = np.radians(self.lon[cand] - lon) * math.cos(math.radians(lat))
        dist = 6371.0 * np.hypot(dlat, dlon)
        j = int(np.argmin(dist))
        return int(cand[j]), float(dist[j])

    def place_of(self, lat: float, lon: float) -> Place | None:
        hit = self.nearest(lat, lon)
        if hit is None:
            return None
        i, km = hit
        gem, kreis, land, staat = (self._name(int(x)) for x in self.reg[self.region[i]])
        in_de = int(self.reg[self.region[i]][3]) == self._de
        ort = self._name(int(self.place[i])) if km <= (MAX_KM_DE if in_de else MAX_KM) else ""
        if in_de and km > MAX_KM_DE * 2:
            gem = ""  # far from any village (forest, lake): the municipality is a guess
        return Place(ort, gem, kreis, land, staat)


_gazetteer: Gazetteer | None = None
_lock = threading.Lock()


def gazetteer() -> Gazetteer:
    global _gazetteer
    with _lock:
        if _gazetteer is None:
            _gazetteer = Gazetteer()
        return _gazetteer


def fold(text: str) -> str:
    """Case, accents and "ß" do not matter: "März" -> "marz", "Straße" -> "strasse"."""
    t = unicodedata.normalize("NFKD", text.casefold().replace("ß", "ss"))
    return "".join(c for c in t if not unicodedata.combining(c))


def normalise(text: str) -> str:
    """For comparing place names: case, accents, "ß" and hyphens do not matter."""
    return " ".join(fold(text).replace("-", " ").split())


def names_of(p: Place) -> list[tuple[str, str]]:
    """(level, normalised name) under which ``p`` can be found: also without
    "Landkreis", "Provinz" & co., each part of "Koserow/Insel Usedom", and the
    first word of a longer name ("Frankfurt am Main", "Paris 04 Hôtel-de-Ville")."""
    out = []
    for level in LEVELS:
        v = getattr(p, level)
        if not v:
            continue
        variants = {v}
        for pre in PREFIXES:
            if v.startswith(pre):
                variants.add(v[len(pre):])
        for part in v.replace(",", "/").split("/"):
            variants.add(part)
            first = part.split()[0] if part.split() else ""
            if first != part and len(first) >= 5 and first.isalpha():
                variants.add(first)
        out.extend((level, n) for n in {normalise(x) for x in variants} if n)
    return out


FILLERS = {"in", "bei", "aus", "am", "an", "im", "um", "nahe", "von"}


def split_query(text: str, known: dict[str, dict[str, set[str]]]) -> tuple[str, str, set[str]] | None:
    """Find a place name in a search text.

    ``known``: {normalised name: {level: {rel, …}}} of the photos searched.
    Returns (place as written, rest of the text, photos at that place) or None.
    The longest name wins; of the levels, the most specific (a place called
    "Meißen" before the district "Meißen")."""
    words = text.split()
    norm = [normalise(w) for w in words]
    for n in range(min(5, len(words)), 0, -1):
        for start in range(0, len(words) - n + 1):
            key = " ".join(norm[start:start + n])
            levels = known.get(key)
            if not levels:
                continue
            rels = next(levels[lv] for lv in LEVELS if lv in levels)
            rest = words[:start] + words[start + n:]
            if start > 0 and normalise(words[start - 1]) in FILLERS:  # "Kuchen in Dresden"
                rest = words[:start - 1] + words[start + n:]
            return " ".join(words[start:start + n]), " ".join(rest), set(rels)
    return None


def index(places: dict[str, str]) -> dict[str, dict[str, set[str]]]:
    """{rel: place key} -> the lookup table for :func:`split_query`."""
    out: dict[str, dict[str, set[str]]] = {}
    for rel, key in places.items():
        for level, name in names_of(Place.from_key(key)):
            out.setdefault(name, {}).setdefault(level, set()).add(rel)
    return out


__all__ = ["GEO_VERSION", "Gazetteer", "Place", "gazetteer", "index", "normalise", "read_gps", "split_query"]
