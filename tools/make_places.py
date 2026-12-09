"""Build ``src/collagen/data/orte.npz``: the place directory for the search by
place name ("Dresden"), from GeoNames (CC BY 4.0, www.geonames.org).

Download into one folder (https://download.geonames.org/export/dump/):
    DE.zip, cities1000.zip, alternateNamesV2.zip (unpacked: DE.txt, cities1000.txt,
    alternateNamesV2.txt), admin1CodesASCII.txt, admin2Codes.txt, countryInfo.txt
then:  python tools/make_places.py ORDNER

Content:
- Germany: every populated place (village, town, district of a town) with its
  municipality, district (Landkreis) and state – "Blasewitz" belongs to Dresden.
- Elsewhere: every place with at least 1000 inhabitants (without districts of
  towns), with region (admin1, admin2) and country.
- German names where GeoNames has them ("München", "Mailand", "Toskana", "Italien").

Format: points ``lat``/``lon`` (float32), ``place`` (index of the place name),
``region`` (index into the region table); regions ``reg`` (n×4 name indices:
municipality, district, state, country; -1 = none); ``names``: UTF-8, one per line.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

SKIP_CODES = {"PPLH", "PPLQ", "PPLW", "PPLF", "PPLCH"}  # historical, abandoned, destroyed, farms


def read_rows(path: Path):
    with open(path, encoding="utf-8") as f:
        for line in f:
            yield line.rstrip("\n").split("\t")


def german_names(path: Path, wanted: set[str], short_first: set[str]) -> dict[str, str]:
    """{geonameid: German name} (preferred names first, no historic or colloquial ones;
    for ``short_first`` the short name: "Deutschland", not "Bundesrepublik Deutschland")."""
    best: dict[str, tuple[int, str]] = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            r = line.rstrip("\n").split("\t")
            if r[2] != "de" or r[1] not in wanted:
                continue
            preferred, short, colloquial, historic = (r[4] == "1", r[5] == "1", r[6] == "1", r[7] == "1")
            if colloquial or historic:
                continue
            rank = 0 if preferred else (2 if short else 1)
            if r[1] in short_first:
                rank = 0 if short else rank + 1
            if r[1] not in best or rank < best[r[1]][0]:
                best[r[1]] = (rank, r[3])
    return {k: v for k, (_r, v) in best.items()}


def main(src: str, dst: str) -> None:
    src_dir = Path(src)
    de = list(read_rows(src_dir / "DE.txt"))
    # abroad without districts of towns: there the town is the place ("Rom", not "Trevi")
    cities = [r for r in read_rows(src_dir / "cities1000.txt") if r[8] != "DE" and r[7] != "PPLX"]
    admin1 = {r[0]: (r[3], r[1]) for r in read_rows(src_dir / "admin1CodesASCII.txt")}  # code -> (id, name)
    admin2 = {r[0]: (r[3], r[1]) for r in read_rows(src_dir / "admin2Codes.txt")}
    countries = {r[0]: (r[16], r[4]) for r in read_rows(src_dir / "countryInfo.txt") if not r[0].startswith("#")}

    places_de = [r for r in de if r[6] == "P" and r[7] not in SKIP_CODES and r[13]]
    adm_de = {(r[7], tuple(r[10:14])): r for r in de if r[7] in ("ADM1", "ADM3", "ADM4")}
    wanted = {r[0] for r in places_de} | {r[0] for r in cities} | {r[0] for r in adm_de.values()}
    wanted |= {v[0] for v in admin1.values()} | {v[0] for v in admin2.values()} | {v[0] for v in countries.values()}
    print(f"{len(places_de)} Orte in Deutschland, {len(cities)} im Ausland; lese deutsche Namen …")
    de_names = german_names(src_dir / "alternateNamesV2.txt", wanted, {v[0] for v in countries.values()})

    def name(gid: str, fallback: str) -> str:
        return de_names.get(gid, fallback)

    names: dict[str, int] = {}

    def nid(s: str) -> int:
        if not s:
            return -1
        return names.setdefault(s, len(names))

    regions: dict[tuple, int] = {}
    lat, lon, place, region = [], [], [], []

    def add(r, reg: tuple) -> None:
        lat.append(float(r[4]))
        lon.append(float(r[5]))
        place.append(nid(name(r[0], r[1])))
        region.append(regions.setdefault(reg, len(regions)))

    country_de = name(countries["DE"][0], "Deutschland")
    for r in places_de:
        a1, a2, a3, a4 = r[10:14]
        gem = adm_de.get(("ADM4", (a1, a2, a3, a4)))
        kreis = adm_de.get(("ADM3", (a1, a2, a3, "")))
        land = admin1.get(f"DE.{a1}")
        add(r, (nid(name(gem[0], gem[1])) if gem else -1,
                nid(name(kreis[0], kreis[1])) if kreis else -1,
                nid(name(land[0], land[1])) if land else -1,
                nid(country_de)))
    for r in cities:
        cc, a1, a2 = r[8], r[10], r[11]
        reg1 = admin1.get(f"{cc}.{a1}")
        reg2 = admin2.get(f"{cc}.{a1}.{a2}")
        country = countries.get(cc)
        add(r, (-1,
                nid(name(reg2[0], reg2[1])) if reg2 else -1,
                nid(name(reg1[0], reg1[1])) if reg1 else -1,
                nid(name(country[0], country[1])) if country else -1))

    reg = np.array(sorted(regions, key=regions.get), dtype=np.int32).reshape(-1, 4)
    text = "\n".join(sorted(names, key=names.get))
    assert "\n" not in "".join(names)
    np.savez_compressed(
        dst, lat=np.array(lat, np.float32), lon=np.array(lon, np.float32), place=np.array(place, np.int32),
        region=np.array(region, np.int32), reg=reg, names=np.frombuffer(text.encode("utf-8"), np.uint8))
    print(f"{len(lat)} Orte, {len(reg)} Regionen, {len(names)} Namen -> {dst} ({Path(dst).stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else str(
        Path(__file__).resolve().parents[1] / "src" / "collagen" / "data" / "orte.npz"))
