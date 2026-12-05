"""Command line: render a collage from a folder without the GUI.

    collagen render ORDNER -o januar.jpg [--layout mosaic] [--seed 3] ...
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .core.layout import KINDS, LayoutRequest, Thresholds, suggest
from .core.photos import expand_paths, read_info, sort_photos
from .core.profiles import ProfileStore
from .core.render import Background, Style, content_area, export
from .core.shapes import ShapeSpec


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="collagen render", description="Collage aus einem Ordner erzeugen.")
    p.add_argument("inputs", nargs="*", type=Path, help="Ordner und/oder Bilddateien")
    p.add_argument("-o", "--output", type=Path, help="Zieldatei (.jpg oder .png)")
    p.add_argument("--profile", default=None, help="Profilname (Standard: erstes Profil)")
    p.add_argument("--list-profiles", action="store_true", help="verfügbare Profile anzeigen")
    p.add_argument("--layout", choices=("auto",) + KINDS, default="auto")
    p.add_argument("--seed", type=int, default=0, help="Variante (\"Neu würfeln\")")
    p.add_argument("--variant", type=int, default=1, help="Nummer des Vorschlags (1 = bester)")
    p.add_argument("--order", choices=("date", "name", "mtime"), default="date")
    p.add_argument("--keep-order", action="store_true", help="Reihenfolge im Layout beibehalten")
    p.add_argument("--gap", type=float, default=3.0, help="Abstand zwischen Fotos in mm")
    p.add_argument("--margin", type=float, default=0.0, help="Außenrand in mm")
    p.add_argument("--border", type=float, default=0.0, help="Rahmenbreite in mm")
    p.add_argument("--border-color", default="#ffffff")
    p.add_argument("--radius", type=float, default=0.0, help="Eckenradius in mm")
    p.add_argument("--background", default="#ffffff", help="Hintergrundfarbe")
    p.add_argument("--shape", choices=("heart", "circle", "star", "text"), default="heart", help="Form für --layout shape")
    p.add_argument("--text", default="2027", help="Text für --shape text")
    p.add_argument("--angle", type=float, default=10.0, help="max. Drehung für scatter/polaroid (Grad)")
    p.add_argument("--shadow", action="store_true", help="Schatten (Standard bei scatter/polaroid)")
    p.add_argument("--quality", type=int, default=95)
    return p


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    store = ProfileStore()
    profiles = store.list()
    if args.list_profiles:
        for pr in profiles:
            w, h = pr.size_px
            print(f"{pr.name}: {pr.width_mm} × {pr.height_mm} mm, {pr.dpi} dpi → {w} × {h} px")
        return 0
    if not args.inputs or not args.output:
        print("Bitte Ordner/Dateien und --output angeben.", file=sys.stderr)
        return 2
    profile = store.get(args.profile) if args.profile else profiles[0]
    if profile is None:
        print(f"Profil nicht gefunden: {args.profile}", file=sys.stderr)
        return 2

    files = expand_paths(args.inputs, recursive=False)
    if not files:
        print("Keine unterstützten Bilder gefunden.", file=sys.stderr)
        return 1
    photos = sort_photos([read_info(f) for f in files], args.order)
    style = Style(
        gap_mm=args.gap,
        margin_mm=args.margin,
        border_mm=args.border,
        border_color=args.border_color,
        radius_mm=args.radius,
        background=Background(color=args.background),
        shadow=args.shadow or args.layout in ("scatter", "polaroid"),
    )
    th = Thresholds()
    req = LayoutRequest(
        aspects=[p.aspect for p in photos],
        pixel_sizes=[(p.width, p.height) for p in photos],
        area=content_area(profile, style),
        gap=style.gap_mm,
        border=style.border_mm,
        zones=profile.zones,
        thresholds=th,
        keep_order=args.keep_order,
        shape=ShapeSpec(args.shape, args.text),
        max_angle=args.angle,
    )
    layouts = suggest(req, args.layout, seed=args.seed, count=max(6, args.variant))
    layout = layouts[min(args.variant, len(layouts)) - 1]
    print(f"{len(photos)} Fotos, Layout: {layout.label}")
    report = export(args.output, profile, layout, photos, style=style, quality=args.quality, thresholds=th)
    print(report.text())
    return 0
