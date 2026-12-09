"""``collagen archiv``: analyse a photo archive without the GUI (e.g. on a NAS).

    collagen archiv analysieren /fotos 2026 --wiederholen 6h
    collagen archiv status /fotos
    collagen archiv beste /fotos "2026/26-01-11 SchneeHerzoBase" -n 10
    collagen archiv suchen /fotos "Trabant Auto" --ordner 2026/26-07
    collagen archiv suchen /fotos --wie "2026/26-05-01 Treffen/IMG_1234.jpg"
"""

from __future__ import annotations

import argparse
import os
import re
import signal
import sys
import time
from datetime import datetime
from pathlib import Path


def parse_interval(text: str) -> float:
    """``6h``, ``30m``, ``1d`` or seconds -> seconds."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([smhd]?)\s*", text.lower())
    if not m:
        raise argparse.ArgumentTypeError(f"ungültiger Abstand: {text} (z. B. 6h, 30m, 1d)")
    return float(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="collagen archiv", description="Fotoarchiv analysieren (z. B. auf dem NAS).")
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("analysieren", help="Fotos analysieren und bewerten (nur neue und geänderte)")
    a.add_argument("wurzel", type=Path, help="Wurzel des Archivs, z. B. die Freigabe „Fotos“")
    a.add_argument("ordner", nargs="*", help="nur diese Unterordner, z. B. 2026 (Standard: alles)")
    a.add_argument("--prozesse", type=int, default=max(1, (os.cpu_count() or 2) - 1),
                   help="gleichzeitig bearbeitete Fotos (Standard: Kerne − 1)")
    a.add_argument("--vorschau", type=int, default=1600,
                   help="lange Seite der Vorschaubilder in Pixel, 0 = keine (Standard: 1600)")
    a.add_argument("--wiederholen", type=parse_interval, default=None, metavar="ABSTAND",
                   help="immer wieder laufen, z. B. 6h (für den Docker-Container)")
    a.add_argument("--limit", type=int, default=None, help="höchstens so viele Fotos analysieren (zum Ausprobieren)")
    a.add_argument("--nice", type=int, default=10, help="niedrigere Priorität, damit das NAS reaktionsfähig bleibt")
    a.add_argument("--ohne-ki", dest="no_ai", action="store_true",
                   help="ohne KI-Bewertung (Ästhetik, Kategorien, Szenen-Ähnlichkeit)")

    s = sub.add_parser("status", help="Stand der Analyse anzeigen")
    s.add_argument("wurzel", type=Path)

    b = sub.add_parser("beste", help="die besten Fotos eines Ordners auflisten")
    b.add_argument("wurzel", type=Path)
    b.add_argument("ordner", help="Ordner relativ zur Wurzel, z. B. \"2026/26-01-11 SchneeHerzoBase\"")
    b.add_argument("-n", type=int, default=12)

    q = sub.add_parser("suchen", help="Fotos nach Bildinhalt suchen (lädt einmalig ein Sprachmodell)")
    q.add_argument("wurzel", type=Path)
    q.add_argument("text", nargs="?", default="",
                   help="was auf den Fotos zu sehen ist, z. B. \"Trabant Auto\" oder \"Kuchen auf dem Tisch\"")
    q.add_argument("--wie", action="append", default=[], metavar="FOTO",
                   help="ähnliche Fotos wie dieses suchen (Pfad relativ zur Wurzel; mehrfach möglich)")
    q.add_argument("--ordner", default="", help="nur Ordner, die so beginnen, z. B. 2026 oder 2026/26-07")
    q.add_argument("--treffer", choices=["weit", "normal", "eng"], default="normal")
    q.add_argument("-n", type=int, default=20)
    return p


def _log(msg: str) -> None:
    print(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {msg}", flush=True)


def analyse(args) -> int:
    from .core.archive import ArchiveAnalyzer

    root = args.wurzel.resolve()
    if not root.is_dir():
        print(f"Ordner nicht gefunden: {root}", file=sys.stderr)
        return 2
    if args.nice:
        try:
            os.nice(args.nice)
        except OSError:
            pass
    stop = {"now": False}

    def on_term(_sig, _frame):  # docker stop: finish cleanly, the next run continues
        stop["now"] = True
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, on_term)
    an = ArchiveAnalyzer(root, args.ordner, workers=args.prozesse, preview_size=args.vorschau, log=_log,
                         ai=False if args.no_ai else None)
    try:
        while True:
            scope = ", ".join(args.ordner) if args.ordner else "alle Ordner"
            ki = "mit KI-Bewertung" if an.rater is not None else "ohne KI-Bewertung"
            _log(f"Analyse startet: {root} ({scope}), {args.prozesse} gleichzeitig, {ki}")
            try:
                st = an.run(limit=args.limit)
            except KeyboardInterrupt:
                _log("Abgebrochen – der nächste Lauf macht dort weiter.")
                an.publish(force=True)
                return 0
            _log("Fertig: " + an._summary(st))
            for e in st.errors[:10]:
                _log(f"  nicht lesbar: {e}")
            if args.wiederholen is None or stop["now"]:
                return 0
            _log(f"Nächster Lauf in {args.wiederholen / 3600:.1f} h.")
            try:
                time.sleep(args.wiederholen)
            except KeyboardInterrupt:
                return 0
    finally:
        an.close()


def status(args) -> int:
    from .core.archive import open_archive

    root = args.wurzel.resolve()
    try:
        a = open_archive(root)
    except Exception as exc:  # noqa: BLE001
        print(f"Kein Archiv unter {root}: {exc}", file=sys.stderr)
        return 2
    st = a.status()
    folders = a.folders()
    print(f"Archiv: {root}")
    if st:
        print(f"Zustand: {st.get('zustand', '?')} – {st.get('meldung', '')} (Stand {st.get('stand', '?')})")
    pub = a.published()
    print(f"Ordner: {len(folders)}, Fotos: {sum(f.photos for f in folders)}, KI-bewertet: {a.ai_count()}, "
          f"mit Ortsangabe: {a.place_count()}"
          + (f", veröffentlicht {pub:%d.%m.%Y %H:%M}" if pub else ""))
    for e in st.get("fehler", [])[:10]:
        print(f"  nicht lesbar: {e}")
    return 0


def best(args) -> int:
    from .core.archive import open_archive

    a = open_archive(args.wurzel.resolve())
    entries = a.best(args.ordner.strip("/"), args.n)
    if not entries:
        print("Keine analysierten Fotos in diesem Ordner.", file=sys.stderr)
        return 1
    for e in entries:
        mark = " ★" if a.favourites().get(e.rel, 0) > 0 else ""
        hints = f"  ({e.hints})" if e.hints else ""
        ki = f"  KI {e.aesthetic:.1f} {e.tag}".rstrip() if e.aesthetic is not None else ""
        print(f"{e.pick:4d}. {e.score or 0:5.1f}  {e.rel}{mark}{ki}{hints}")
    return 0


def find(args) -> int:
    from .core import places, search
    from .core.archive import open_archive

    if not args.text.strip() and not args.wie:
        print("Suchtext oder --wie FOTO angeben.", file=sys.stderr)
        return 2
    a = open_archive(args.wurzel.resolve())
    prefix = args.ordner.strip("/")
    folders = [f.folder for f in a.folders() if f.folder.startswith(prefix)]
    only = None
    hit = places.split_query(args.text, places.index(a.places(folders)))
    if hit is not None:
        place, args.text, only = hit
        print(f"Ort: {place} ({len(only)} Fotos)", file=sys.stderr)
    if args.text.strip():
        missing = search.missing_packages()
        if missing:
            print(f"Für die Suche fehlen Python-Pakete: {', '.join(missing)}", file=sys.stderr)
            return 2
        if not search.model_ready():
            print(f"Lade einmalig das Suchmodell ({search.DOWNLOAD_SIZE / 1e6:.0f} MB) …", file=sys.stderr)
            search.download()
    examples = [w.strip("/") for w in args.wie]
    example = None
    if examples:
        example = search.example_vector(list(a.embeddings_of(examples).values()))
        if example is None:
            print("Für die Beispielfotos gibt es keine KI-Daten.", file=sys.stderr)
            return 1
    if only is not None and not args.text.strip() and not examples:
        ch = a.choose(a.entries_in(folders), args.n, only=only, across=True)
        for e in ch.entries:
            print(e.rel)
        return 0 if ch.entries else 1
    emb = a.embeddings(folders)
    if not emb:
        print("Keine KI-Daten zum Durchsuchen (NAS-Programm aktualisieren oder KI-Bewertung abwarten).",
              file=sys.stderr)
        return 1
    rel = search.relevance(search.get_encoder() if args.text.strip() else None, args.text, emb, example)
    ch = a.choose(a.entries_in(folders), args.n, show_hidden=True, relevance=rel,
                  min_relevance=search.cutoff(rel, args.treffer, exclude=set(examples)), only=only)
    for e in ch.entries:
        print(f"{rel[e.rel]:5.2f}  {e.rel}")
    print(f"{ch.matching} Treffer in {len(emb)} Fotos", file=sys.stderr)
    return 0 if ch.entries else 1


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    return {"analysieren": analyse, "status": status, "beste": best, "suchen": find}[args.cmd](args)
