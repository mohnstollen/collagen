"""Calendar projects: 13 collages (cover + January to December) that share format,
style and export settings, with batch export to ``00_Deckblatt.jpg`` …"""

from __future__ import annotations

import json
import os
import re
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .mounts import clear_cache as clear_mount_cache, relocate
from .photos import PhotoInfo, scan_folder
from .project import FILE_SUFFIX, FILE_VERSION, Project, read_infos
from .render import ExportReport, export

PAGE_NAMES = [
    "Deckblatt", "Januar", "Februar", "März", "April", "Mai", "Juni",
    "Juli", "August", "September", "Oktober", "November", "Dezember",
]
PAGE_COUNT = len(PAGE_NAMES)
SHORT_NAMES = ["Titel", "Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"]

# words in folder names that point to a page (lower case, umlauts folded)
_WORDS = {
    0: ("deckblatt", "titel", "titelbild", "titelseite", "cover", "deckseite"),
    1: ("januar", "jan", "january", "jaenner", "janner"),
    2: ("februar", "feb", "february", "feber"),
    3: ("maerz", "marz", "mar", "march", "mrz"),
    4: ("april", "apr"),
    5: ("mai", "may"),
    6: ("juni", "jun", "june"),
    7: ("juli", "jul", "july"),
    8: ("august", "aug"),
    9: ("september", "sep", "sept"),
    10: ("oktober", "okt", "october", "oct"),
    11: ("november", "nov"),
    12: ("dezember", "dez", "december", "dec"),
}
_WORD_TO_PAGE = {w: i for i, words in _WORDS.items() for w in words}
SHARED_KEYS = ("profile", "style", "thresholds", "export")


def page_stem(index: int) -> str:
    """File name without suffix for a page: ``00_Deckblatt``, ``01_Januar`` …"""
    return f"{index:02d}_{PAGE_NAMES[index]}"


def _fold(text: str) -> str:
    text = text.lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.replace(a, b)
    return text


def match_page(folder_name: str) -> int | None:
    """Which page a folder belongs to: ``01_Januar``, ``1 Jan``, ``Januar``,
    ``2027-03``, ``Deckblatt`` … ``None`` if the name says nothing."""
    name = _fold(folder_name)
    m = re.match(r"^\s*(\d{1,2})(?!\d)", name)
    if m and 0 <= int(m.group(1)) <= 12:
        return int(m.group(1))
    m = re.match(r"^\s*\d{4}[-_. ](\d{1,2})(?!\d)", name)  # 2027-03
    if m and 1 <= int(m.group(1)) <= 12:
        return int(m.group(1))
    for token in re.split(r"[^a-z]+", name):
        if token in _WORD_TO_PAGE:
            return _WORD_TO_PAGE[token]
    return None


def assign_folders(root: Path) -> dict[int, Path]:
    """Map pages to the subfolders of ``root`` (first match wins, sorted by name)."""
    out: dict[int, Path] = {}
    for sub in sorted((p for p in Path(root).iterdir() if p.is_dir() and not p.name.startswith(".")),
                      key=lambda p: p.name.lower()):
        page = match_page(sub.name)
        if page is not None and page not in out:
            out[page] = sub
    return out


def assign_by_date(infos: list[PhotoInfo], year: int | None = None) -> tuple[dict[int, list[Path]], list[Path]]:
    """Group photos by the month they were taken. Returns the pages and the photos
    without a usable date (or from another year)."""
    pages: dict[int, list[Path]] = {}
    rest: list[Path] = []
    for info in infos:
        if info.taken is None or (year and info.taken.year != year):
            rest.append(info.path)
        else:
            pages.setdefault(info.taken.month, []).append(info.path)
    return pages, rest


@dataclass
class Calendar:
    pages: list[Project] = field(default_factory=list)
    current: int = 0
    root: Path | None = None
    check_duplicates: bool = True
    shared: list[Path] = field(default_factory=list)  # pool offered on every page
    shared_folders: list[Path] = field(default_factory=list)  # watched folders of the shared pool

    def __post_init__(self) -> None:
        if not self.pages:
            self.pages = [Project() for _ in range(PAGE_COUNT)]
        self.share_from(self.pages[0])

    @classmethod
    def from_template(cls, template: Project) -> "Calendar":
        """An empty calendar with the format and style of ``template``."""
        pages = []
        for _ in range(PAGE_COUNT):
            pages.append(Project(order=template.order))
        cal = cls(pages)
        cal.share_from(Project(
            profile=template.profile, style=deepcopy(template.style),
            thresholds=deepcopy(template.thresholds), quality=template.quality,
        ))
        return cal

    @property
    def page(self) -> Project:
        return self.pages[self.current]

    def share_from(self, source: Project) -> None:
        """Make every page use the format, style and export settings of ``source``."""
        for p in self.pages:
            p.profile, p.style, p.thresholds, p.quality = source.profile, source.style, source.thresholds, source.quality

    # ------------------------------------------------------------ shared pool
    def add_shared(self, paths: list[Path], infos: dict[Path, PhotoInfo]) -> list[Path]:
        """Offer photos on every page (in the pools, not in the collages)."""
        known = set(self.shared)
        new = [Path(p) for p in paths if Path(p) not in known]
        self.shared.extend(new)
        self.sync_shared(infos)
        return new

    def remove_shared(self, paths: list[Path]) -> None:
        """Take photos out of the shared pool. Pages that use them keep them."""
        gone = set(paths)
        self.shared = [p for p in self.shared if p not in gone]
        for page in self.pages:
            unused = [p for p in page.photos if p in gone and p in page.excluded]
            if unused:
                page.remove_photos(unused)

    def sync_shared(self, infos: dict[Path, PhotoInfo]) -> None:
        """Make sure every page's pool offers the shared photos."""
        if not self.shared:
            return
        for page in self.pages:
            have = set(page.photos) | page.dismissed
            missing = [p for p in self.shared if p not in have]
            if missing:
                page.add_photos(missing, infos, use=False)

    def unused_photos(self) -> dict[int, list[Path]]:
        """Per page: the photos in its pool that are not in its collage."""
        return {i: u for i, page in enumerate(self.pages) if (u := page.unused_photos())}

    def remove_unused(self, pages: list[int] | None = None) -> int:
        """Take the unused photos out of the pools of ``pages`` (default: all).
        Shared photos used on no page at all leave the shared pool, too."""
        pages = list(range(len(self.pages))) if pages is None else pages
        count = sum(len(self.pages[i].remove_unused()) for i in pages)
        if len(pages) == len(self.pages) and self.shared:
            used = {c.path for page in self.pages for c in page.cells}
            self.shared = [p for p in self.shared if p in used]
        return count

    def used_on(self) -> dict[Path, list[int]]:
        """For every photo used in a collage: the pages it appears on."""
        out: dict[Path, list[int]] = {}
        for i, page in enumerate(self.pages):
            for c in page.cells:
                out.setdefault(c.path, []).append(i)
        return out

    def all_photos(self) -> list[Path]:
        seen, out = set(), []
        for p in self.pages:
            for path in p.photos:
                if path not in seen:
                    seen.add(path)
                    out.append(path)
        return out

    def is_empty(self) -> bool:
        return not any(p.photos for p in self.pages)

    def duplicates(self) -> dict[Path, list[int]]:
        """Photos used on more than one page (also copies with the same name and
        size in different folders). Maps one of the paths to the page numbers."""
        def ident(path: Path):
            try:
                return (path.name.lower(), path.stat().st_size)
            except OSError:
                return (str(path),)

        seen: dict[tuple, tuple[Path, list[int]]] = {}
        for i, page in enumerate(self.pages):
            for key in {ident(c.path): c.path for c in page.cells}.items():
                k, path = key
                entry = seen.setdefault(k, (path, []))
                if i not in entry[1]:
                    entry[1].append(i)
        return {path: idx for path, idx in seen.values() if len(idx) > 1}

    def duplicates_on(self, index: int) -> dict[Path, list[int]]:
        """Duplicate photos used on page ``index``, with the other pages they appear on."""
        own = {c.path.name.lower() for c in self.pages[index].cells}
        return {p: [i for i in idx if i != index] for p, idx in self.duplicates().items()
                if index in idx and p.name.lower() in own}

    # ------------------------------------------------------------ (de)serialisation
    def to_dict(self, base: Path | None = None) -> dict:
        def rel(p: Path) -> str:
            if base is None:
                return str(p)
            try:
                return os.path.relpath(p, base)
            except ValueError:
                return str(p)

        shared = set(self.shared)
        pages = []
        for p in self.pages:
            d = p.to_dict(base)
            for k in SHARED_KEYS + ("version",):
                d.pop(k, None)
            # unused shared photos are implied by the shared pool
            implied = {rel(x) for x in p.photos if x in shared and x in p.excluded}
            if implied:
                d["photos"] = [x for x in d["photos"] if x not in implied]
                d["excluded"] = [x for x in d["excluded"] if x not in implied]
            pages.append(d)
        first = self.pages[0].to_dict(base)
        root = None
        if self.root is not None:
            root = os.path.relpath(self.root, base) if base is not None else str(self.root)
        return {
            "version": FILE_VERSION,
            "calendar": True,
            **{k: first[k] for k in SHARED_KEYS},
            "pages": pages,
            "current": self.current,
            "root": root,
            "check_duplicates": self.check_duplicates,
            "shared": [rel(p) for p in self.shared],
            "shared_folders": [rel(f) for f in self.shared_folders],
        }

    @classmethod
    def from_dict(cls, d: dict, base: Path | None = None) -> "Calendar":
        shared = {k: d[k] for k in SHARED_KEYS if k in d}
        pages = [Project.from_dict({**pd, **shared}, base) for pd in d.get("pages", [])]
        pages = (pages + [Project() for _ in range(PAGE_COUNT)])[:PAGE_COUNT]
        def ab(s):
            if s is None:
                return None
            p = Path(s)
            if not p.is_absolute() and base is not None:
                p = Path(os.path.normpath(base / p))
            return relocate(p)

        cal = cls(pages, int(d.get("current", 0)) % PAGE_COUNT, ab(d.get("root")), bool(d.get("check_duplicates", True)),
                  [ab(s) for s in d.get("shared", [])],
                  [ab(s) for s in d.get("shared_folders", [d["shared_folder"]] if d.get("shared_folder") else [])])
        # restore the implied shared photos (sorted by name until real metadata is read)
        for page in cal.pages:
            have = set(page.photos) | page.dismissed
            missing = [p for p in cal.shared if p not in have]
            page.photos.extend(missing)
            page.excluded.update(missing)
        return cal

    def save(self, path: Path) -> None:
        path = Path(path)
        data = self.to_dict(base=path.parent.resolve())
        tmp = path.with_name(f".{path.name}.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)

    def missing_files(self) -> list[Path]:
        return [p for p in self.all_photos() if not p.exists()]

    def relink(self, folder: Path) -> dict[Path, Path]:
        found: dict[Path, Path] = {}
        for p in self.pages:
            found.update(p.relink(folder))
        self.shared = [found.get(p, p) for p in self.shared]
        return found


def load_document(path: Path) -> Project | Calendar:
    """Open a ``.collagen`` file: a single collage or a calendar."""
    path = Path(path)
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if int(data.get("version", 1)) > FILE_VERSION:
        raise ValueError("Die Projektdatei stammt aus einer neueren Version.")
    base = path.parent.resolve()
    clear_mount_cache()
    if data.get("calendar"):
        return Calendar.from_dict(data, base)
    return Project.from_dict(data, base)


@dataclass
class CalendarImport:
    calendar: Calendar
    infos: dict[Path, PhotoInfo]
    failed: list[Path]
    unassigned: list[Path]  # photos that fit no page (no date, other year)
    found: dict[int, int]  # page -> number of photos


def build_calendar(
    root: Path,
    by: str = "folders",
    template: Project | None = None,
    year: int | None = None,
    use: bool = False,
) -> CalendarImport:
    """Create a calendar from a folder.

    ``by="folders"``: one subfolder per page (``00_Deckblatt``, ``01_Januar`` …);
    each page watches its folder. ``by="shared"``: all photos of the folder are
    offered in the pool of every page (pick per page). ``by="date"``: all photos below ``root`` are
    sorted into the months they were taken; photos without a date go into the
    cover's pool. With ``use`` the photos go straight into the collages,
    otherwise only into the pools.
    """
    root = Path(root)
    cal = Calendar.from_template(template or Project())
    cal.root = root
    infos: dict[Path, PhotoInfo] = {}
    failed: list[Path] = []
    unassigned: list[Path] = []
    if by == "folders":
        for page, folder in assign_folders(root).items():
            files = scan_folder(folder)
            got, bad = read_infos(files)
            infos.update(got)
            failed += bad
            prj = cal.pages[page]
            prj.watch_folder = folder
            prj.add_photos([f for f in files if f in got], infos, use=use)
    elif by == "shared":
        top = scan_folder(root)
        files = top or scan_folder(root, recursive=True)
        infos, failed = read_infos(files)
        cal.shared_folders = [root] if top else []
        cal.add_shared([f for f in files if f in infos], infos)
    elif by == "date":
        files = scan_folder(root, recursive=True)
        infos, failed = read_infos(files)
        pages, unassigned = assign_by_date([infos[f] for f in files if f in infos], year)
        for page, paths in pages.items():
            cal.pages[page].add_photos(paths, infos, use=use)
        if unassigned:
            cal.pages[0].add_photos(unassigned, infos, use=False)
    else:
        raise ValueError(f"unbekannte Zuordnung: {by}")
    found = {i: len(p.photos) for i, p in enumerate(cal.pages) if p.photos} if by != "shared" else (
        {0: len(cal.shared)} if cal.shared else {})
    return CalendarImport(cal, infos, failed, unassigned, found)


@dataclass
class PageExport:
    index: int
    report: ExportReport | None
    error: str = ""


def export_calendar(
    folder: Path,
    cal: Calendar,
    infos: dict[Path, PhotoInfo],
    fmt: str = "jpg",
    progress: Callable[[int, int], None] | None = None,
    faces: dict[Path, list] | None = None,
) -> list[PageExport]:
    """Export every page with photos as ``00_Deckblatt.jpg`` … into ``folder``.

    Pages whose layout no longer fits the shared format are laid out again first.
    """
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    todo = [i for i, p in enumerate(cal.pages) if p.cells or p.active_photos()]
    results: list[PageExport] = []
    for n, i in enumerate(todo):
        if progress:
            progress(n, len(todo))
        page = cal.pages[i]
        missing = [c.path for c in page.cells if c.path not in infos or not c.path.exists()]
        if missing:
            results.append(PageExport(i, None, f"{len(missing)} Fotos fehlen (z. B. {missing[0].name})"))
            continue
        if page.needs_relayout():
            page.relayout(infos, faces)
        if not page.cells:
            continue
        layout, photos, crops = page.render_inputs(infos, faces)
        path = folder / f"{page_stem(i)}.{fmt}"
        try:
            report = export(path, page.profile, layout, photos, crops, page.style, page.quality, page.thresholds)
            results.append(PageExport(i, report))
        except Exception as exc:  # noqa: BLE001 - report and continue with the next page
            results.append(PageExport(i, None, str(exc)))
    if progress:
        progress(len(todo), len(todo))
    return results


def export_summary(results: list[PageExport], folder: Path) -> str:
    lines = [f"Ordner: {folder}", ""]
    labels = {"green": "grün", "yellow": "gelb", "red": "rot"}
    for r in results:
        name = f"{page_stem(r.index)}"
        if r.report is None:
            lines.append(f"✗ {name}: {r.error}")
            continue
        w = r.report.worst
        dpi = f"min. {w.dpi:.0f} dpi ({labels[w.status]})" if w else ""
        lines.append(f"✓ {name}  {r.report.file_size / 1e6:.1f} MB  {dpi}")
        if r.report.note:
            lines.append(f"    {r.report.note}")
    return "\n".join(lines)


__all__ = [
    "PAGE_NAMES", "PAGE_COUNT", "SHORT_NAMES", "Calendar", "CalendarImport", "PageExport", "page_stem",
    "match_page", "assign_folders", "assign_by_date", "build_calendar", "export_calendar", "export_summary",
    "load_document", "FILE_SUFFIX",
]
