"""Command line without the GUI.

    collagen render ORDNER -o januar.jpg [--layout mosaic] [--seed 3] ...
    collagen kalender HAUPTORDNER -o Export/ [--nach datum] ...
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .core.adjust import Adjust
from .core.layout import KINDS, LayoutRequest, Thresholds, suggest
from .core.photos import expand_paths, read_info, sort_photos
from .core.profiles import ProfileStore
from .core.render import Background, Style, content_area, export
from .core.shapes import ShapeSpec


def shape_from_arg(value: str, text: str) -> ShapeSpec:
    """``--shape``: a built-in name or the path of an SVG/PNG shape."""
    if value in ("heart", "circle", "star", "text"):
        return ShapeSpec(value, text)
    path = Path(value).expanduser()
    if not path.is_file():
        raise SystemExit(f"Form nicht gefunden: {value} (heart, circle, star, text oder eine SVG-/PNG-Datei)")
    return ShapeSpec("custom", text, str(path.resolve()))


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
    p.add_argument("--shape", default="heart",
                   help="Form für --layout shape: heart, circle, star, text oder eine SVG-/PNG-Datei")
    p.add_argument("--text", default="2027", help="Text für --shape text")
    p.add_argument("--angle", type=float, default=10.0, help="max. Drehung für scatter/polaroid (Grad)")
    p.add_argument("--shadow", action="store_true", help="Schatten (Standard bei scatter/polaroid)")
    p.add_argument("--deko", "--deco", dest="deco", choices=("none", "tape", "pin", "mixed"), default="none",
                   help="Klebeband (tape), Pinnnadeln (pin) oder beides (mixed) auf den Fotos")
    p.add_argument("--filter", choices=("none", "bw", "sepia", "vintage", "warm", "cool", "fade"), default="none",
                   help="einheitlicher Filter für alle Fotos")
    p.add_argument("--auto-korrektur", dest="auto_fix", action="store_true",
                   help="Tonwert und Weißabgleich automatisch korrigieren")
    p.add_argument("--quality", type=int, default=95)
    p.add_argument("--no-smart-crop", action="store_true", help="Gesichter beim Zuschnitt nicht berücksichtigen")
    return p


def detect_faces_for(paths: list[Path]) -> dict[Path, list]:
    """Faces per photo (uses the analysis cache of the GUI)."""
    from .core.analysis import AnalysisCache, measure_many

    try:
        cache = AnalysisCache()
    except Exception:  # noqa: BLE001 - works without cache
        cache = None
    metrics = measure_many(paths, cache)
    return {p: m.faces for p, m in metrics.items() if m.faces}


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
        deco=args.deco,
        adjust=Adjust(auto=args.auto_fix, filter=args.filter),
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
        shape=shape_from_arg(args.shape, args.text),
        max_angle=args.angle,
    )
    faces = {} if args.no_smart_crop else detect_faces_for([p.path for p in photos])
    if faces:
        req.faces = [faces.get(p.path, []) for p in photos]
    layouts = suggest(req, args.layout, seed=args.seed, count=max(6, args.variant))
    layout = layouts[min(args.variant, len(layouts)) - 1]
    print(f"{len(photos)} Fotos, Layout: {layout.label}" + (f", Gesichter in {len(faces)} Fotos" if faces else ""))
    crops = {}
    if faces:
        from .core.faces import auto_crop
        from .core.layout import photo_area

        for i, cell in enumerate(layout.cells):
            info = photos[cell.photo]
            aspect = photo_area(cell.rect, style.border_mm, layout.frame).aspect
            crops[i] = auto_crop(info.width, info.height, aspect, faces.get(info.path))
    report = export(args.output, profile, layout, photos, crops, style=style, quality=args.quality, thresholds=th)
    print(report.text())
    return 0


def build_calendar_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="collagen kalender",
        description="Alle Kalenderseiten exportieren (00_Deckblatt.jpg, 01_Januar.jpg …): "
        "aus einem Hauptordner mit einem Unterordner pro Seite, nach Aufnahmedatum, "
        "oder aus einem gespeicherten Kalenderprojekt (.collagen).",
    )
    p.add_argument("input", type=Path, help="Hauptordner oder Kalenderprojekt (.collagen)")
    p.add_argument("-o", "--output", type=Path, required=True, help="Zielordner")
    p.add_argument("--nach", choices=("ordner", "datum"), default="ordner", help="Zuordnung der Fotos zu den Seiten")
    p.add_argument("--jahr", type=int, default=0, help="bei --nach datum: nur Fotos aus diesem Jahr")
    p.add_argument("--profile", default=None, help="Profilname (Standard: erstes Profil)")
    p.add_argument("--layout", choices=("auto",) + KINDS, default="auto", help="Layout aller Seiten")
    p.add_argument("--gap", type=float, default=3.0, help="Abstand zwischen Fotos in mm")
    p.add_argument("--margin", type=float, default=0.0, help="Außenrand in mm")
    p.add_argument("--background", default="#ffffff", help="Hintergrundfarbe")
    p.add_argument("--quality", type=int, default=95)
    p.add_argument("--no-smart-crop", action="store_true", help="Gesichter beim Zuschnitt nicht berücksichtigen")
    return p


def calendar_main(argv: list[str]) -> int:
    from .core.calendar import Calendar, build_calendar, export_calendar, export_summary, load_document
    from .core.project import FILE_SUFFIX, Project, read_infos

    args = build_calendar_parser().parse_args(argv)
    if args.input.suffix == FILE_SUFFIX:
        doc = load_document(args.input)
        if not isinstance(doc, Calendar):
            print("Das Projekt ist kein Kalender. Für einzelne Collagen: collagen render", file=sys.stderr)
            return 2
        cal = doc
        infos, failed = read_infos([p for p in cal.all_photos() if p.exists()])
    elif args.input.is_dir():
        store = ProfileStore()
        profile = store.get(args.profile) if args.profile else store.list()[0]
        if profile is None:
            print(f"Profil nicht gefunden: {args.profile}", file=sys.stderr)
            return 2
        style = Style(gap_mm=args.gap, margin_mm=args.margin, background=Background(color=args.background),
                      shadow=args.layout in ("scatter", "polaroid"))
        template = Project(profile=profile, style=style, quality=args.quality)
        imp = build_calendar(args.input, "folders" if args.nach == "ordner" else "date",
                             template, args.jahr or None, use=True)
        cal, infos, failed = imp.calendar, imp.infos, imp.failed
        for page in cal.pages:
            page.layout_kind = args.layout
        if not imp.found:
            print("Keine Fotos zugeordnet. Unterordner z. B. „01_Januar“ nennen oder --nach datum verwenden.",
                  file=sys.stderr)
            return 1
    else:
        print(f"Nicht gefunden: {args.input}", file=sys.stderr)
        return 2
    if failed:
        print(f"{len(failed)} Dateien konnten nicht gelesen werden.", file=sys.stderr)
    faces = {} if args.no_smart_crop else detect_faces_for(list(infos))
    if args.no_smart_crop:
        cal.pages[0].style.smart_crop = False
    results = export_calendar(args.output, cal, infos, faces=faces,
                              progress=lambda d, t: print(f"\rSeite {d}/{t} …", end="", file=sys.stderr, flush=True))
    print(file=sys.stderr)
    print(export_summary(results, args.output))
    return 0 if all(r.report is not None for r in results) else 1
