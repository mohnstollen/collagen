"""Photo archive: analyse a large photo collection once (e.g. on a NAS) and use the
results on the laptop.

Everything lives in a hidden folder at the root of the archive (e.g. the share
"Fotos")::

    .collagen/arbeit.sqlite        working database, only the analyser writes it
    .collagen/archiv.sqlite        snapshot for readers, replaced as a whole
    .collagen/vorschau/ab/<id>.jpg previews (upright, sRGB)
    .collagen/status.json          progress of the analyser
    .collagen/favoriten.json       stars set on the laptop

Photos are stored relative to that root, so the NAS (``/fotos/2026/…``) and the
laptop (``/mnt/nas/Fotos/2026/…``) find the same entries. A photo's analysis is
keyed by a hash of its content (size, beginning and end of the file): moving or
renaming photos into themed folders does not analyse them again.

Readers never open the shared database over the network: they copy the snapshot
to the local cache when it changed (SQLite over SMB is not reliable).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import threading
import time
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

import numpy as np
from PIL import Image

from .analysis import ANALYSIS_VERSION, ANALYSIS_SIZE, Metrics, Quality, assess, measure
from .photos import PhotoInfo, is_supported, load_proxy, read_info

DIR = ".collagen"
SNAPSHOT = "archiv.sqlite"
WORK = "arbeit.sqlite"
PREVIEWS = "vorschau"
STATUS = "status.json"
FAVOURITES = "favoriten.json"
SCHEMA = 1
PREVIEW_SIZE = 1600  # = proxy size of the GUI, so the laptop never needs the originals for previews
PREVIEW_QUALITY = 85
MTIME_TOLERANCE = 2.0  # seconds; SMB and FAT round timestamps

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS photos (
    id TEXT PRIMARY KEY, version INT, width INT, height INT, taken TEXT, metrics TEXT, preview INT);
CREATE TABLE IF NOT EXISTS files (
    rel TEXT PRIMARY KEY, folder TEXT, size INT, mtime REAL, id TEXT, error TEXT,
    score REAL, hints TEXT, flags TEXT, grp INT, best INT, pick INT);
CREATE INDEX IF NOT EXISTS files_folder ON files(folder);
CREATE INDEX IF NOT EXISTS files_id ON files(id);
CREATE TABLE IF NOT EXISTS folders (
    folder TEXT PRIMARY KEY, photos INT, first TEXT, last TEXT, dirty INT);
CREATE TABLE IF NOT EXISTS ai (
    id TEXT PRIMARY KEY, version INT, aesthetic REAL, junk REAL, tag TEXT, emb BLOB);
CREATE TABLE IF NOT EXISTS geo (
    id TEXT PRIMARY KEY, version INT, lat REAL, lon REAL, place TEXT);
"""


def _nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def rel_key(root: Path, path: Path) -> str:
    """``path`` relative to the archive root, as stored in the database."""
    return _nfc(Path(path).relative_to(root).as_posix())


def folder_of(rel: str) -> str:
    return rel.rsplit("/", 1)[0] if "/" in rel else ""


def content_id(path: Path, size: int | None = None) -> str:
    """Identify a file by its content without reading all of it."""
    size = os.path.getsize(path) if size is None else size
    h = hashlib.sha1(str(size).encode())
    with open(path, "rb") as f:
        h.update(f.read(65536))
        if size > 131072:
            f.seek(-65536, os.SEEK_END)
            h.update(f.read(65536))
    return h.hexdigest()[:24]


def preview_rel(pid: str) -> str:
    return f"{PREVIEWS}/{pid[:2]}/{pid}.jpg"


def _skip_dir(name: str) -> bool:
    # hidden folders, the NAS's own folders (@eaDir, #recycle, …)
    return name.startswith((".", "@", "#", "$")) or name.lower() in ("lost+found",)


def _iso(d: datetime | None) -> str | None:
    return d.isoformat(timespec="seconds") if d else None


def _from_iso(s: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(s) if s else None
    except ValueError:
        return None


def _with_ai(m: Metrics, aesthetic, junk, tag) -> Metrics:
    """Metrics with the AI rating of the NAS attached (if there is one)."""
    if aesthetic is not None:
        m.aesthetic, m.junk, m.tag = float(aesthetic), float(junk or 0.0), tag or ""
    return m


def format_duration(seconds: float) -> str:
    seconds = int(max(0, seconds))
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    if h:
        return f"{h} h {m:02d} min"
    if m:
        return f"{m} min {s:02d} s"
    return f"{s} s"


# ====================================================================== analyser
@dataclass
class RunStats:
    found: int = 0
    analysed: int = 0
    reused: int = 0  # moved/copied photos recognised by their content
    rated: int = 0  # AI rating added
    located: int = 0  # GPS position read and place assigned
    unchanged: int = 0
    removed: int = 0
    failed: int = 0
    folders: int = 0
    seconds: float = 0.0
    errors: list[str] = field(default_factory=list)


def _analyse_file(path: Path, preview_path: Path | None, preview_size: int):
    """Worker: info, metrics, preview and the decoded image of one photo (no database access)."""
    info = read_info(path)
    size = max(ANALYSIS_SIZE, preview_size)
    img = load_proxy(path, size).convert("RGB")
    m = measure(img)
    stored = 0
    if preview_path is not None and preview_size > 0:
        pv = img
        if max(pv.size) > preview_size:
            pv = pv.copy()
            pv.thumbnail((preview_size, preview_size))
        preview_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = preview_path.with_name(preview_path.name + ".tmp")
        pv.save(tmp, "JPEG", quality=PREVIEW_QUALITY, optimize=True)
        os.replace(tmp, preview_path)
        stored = max(pv.size)
    return info, m, stored, img


def _load_for_ai(path: Path, preview: Path | None) -> Image.Image:
    """A small copy for the AI rating: the stored preview, else the original."""
    if preview is not None and preview.is_file():
        with Image.open(preview) as im:
            im.draft("RGB", (448, 448))
            return im.convert("RGB")
    return load_proxy(path, ANALYSIS_SIZE)


class ArchiveAnalyzer:
    """Analyse all photos below ``root`` (or the sub-folders ``only``), incrementally.

    Unchanged photos are skipped, moved ones are recognised by their content, and
    an interrupted run continues where it stopped. ``log`` receives progress lines.
    """

    def __init__(
        self,
        root: Path,
        only: list[str] | None = None,
        workers: int = 3,
        preview_size: int = PREVIEW_SIZE,
        log: Callable[[str], None] = print,
        publish_every: float = 900.0,
        ai: bool | None = None,
    ):
        """``ai``: rate with the CLIP model (None = if it is installed)."""
        self.root = Path(root)
        self.only = [_nfc(o.strip("/")) for o in (only or []) if o.strip("/")]
        self.workers = max(1, workers)
        self.preview_size = preview_size
        self.log = log
        self.publish_every = publish_every
        self.dir = self.root / DIR
        self.dir.mkdir(exist_ok=True)
        try:  # the laptop writes favourites here (the analyser may run as another user)
            os.chmod(self.dir, 0o777)
        except OSError:
            pass
        self.db = sqlite3.connect(str(self.dir / WORK))
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(_SCHEMA_SQL)
        self.db.execute("INSERT OR REPLACE INTO meta VALUES ('schema', ?)", (str(SCHEMA),))
        self.db.commit()
        self._last_publish = 0.0
        self.rater = None
        if ai or ai is None:
            from . import ai as ai_mod

            if ai_mod.available():
                self.rater = ai_mod.get_rater()
            elif ai:
                raise RuntimeError(f"KI-Modell nicht gefunden: {ai_mod.model_path()}")

    # ------------------------------------------------------------------ scanning
    def _scan(self) -> dict[str, tuple[Path, int, float]]:
        """{rel: (path, size, mtime)} of all supported photos below the scanned folders."""
        found: dict[str, tuple[Path, int, float]] = {}
        starts = [self.root / o for o in self.only] if self.only else [self.root]
        for start in starts:
            if not start.is_dir():
                self.log(f"Ordner nicht gefunden: {start}")
                continue
            for dirpath, dirnames, filenames in os.walk(start):
                dirnames[:] = sorted(d for d in dirnames if not _skip_dir(d))
                for name in filenames:
                    p = Path(dirpath) / name
                    if not is_supported(p):
                        continue
                    try:
                        st = p.stat()
                    except OSError:
                        continue
                    found[rel_key(self.root, p)] = (p, st.st_size, st.st_mtime)
        return found

    def _in_scope(self, rel: str) -> bool:
        return not self.only or any(rel == o or rel.startswith(o + "/") for o in self.only)

    # ------------------------------------------------------------------ run
    def run(self, limit: int | None = None) -> RunStats:
        t0 = time.monotonic()
        stats = RunStats()
        self._status("läuft", "Suche Fotos …")
        found = self._scan()
        stats.found = len(found)
        db = self.db
        known = {
            r[0]: (r[1], r[2], r[3], r[4])
            for r in db.execute("SELECT rel, size, mtime, id, error FROM files")
        }
        valid = {
            r[0]: r[1]
            for r in db.execute("SELECT id, preview FROM photos WHERE version = ?", (ANALYSIS_VERSION,))
        }
        from .ai import AI_VERSION

        rated = {r[0] for r in db.execute("SELECT id FROM ai WHERE version = ?", (AI_VERSION,))}
        ai_only: set[str] = set()  # unchanged photos that only lack the AI rating
        dirty: set[str] = set()

        # files that are gone
        gone = [rel for rel in known if self._in_scope(rel) and rel not in found]
        for rel in gone:
            db.execute("DELETE FROM files WHERE rel = ?", (rel,))
            dirty.add(folder_of(rel))
        stats.removed = len(gone)

        def needs_preview(pid: str) -> bool:
            return self.preview_size > 0 and not valid.get(pid)

        todo: list[str] = []
        for rel, (_p, size, mtime) in found.items():
            k = known.get(rel)
            if k is not None and k[0] == size and abs((k[1] or 0) - mtime) <= MTIME_TOLERANCE:
                if k[3] and not k[2]:  # failed before and unchanged since: don't retry every run
                    stats.unchanged += 1
                    continue
                if k[2] in valid and not needs_preview(k[2]):
                    if self.rater is None or k[2] in rated:
                        stats.unchanged += 1
                        continue
                    ai_only.add(rel)
            todo.append(rel)
        todo.sort()
        if limit is not None:
            todo = todo[:limit]
        if todo:
            new = len([r for r in todo if r not in ai_only])
            msg = f"{stats.found} Fotos gefunden, {new} neu oder geändert, {stats.unchanged} unverändert"
            if ai_only:
                msg += f", {len(ai_only)} bekommen die KI-Bewertung"
            self.log(msg + "." + ("" if self.rater else " (ohne KI-Bewertung: Modell nicht installiert)"))
        self._process(todo, found, valid, rated, ai_only, dirty, stats, t0)
        self._locate(found, stats)

        # folders: rate and rank again where something changed
        db.execute("DELETE FROM folders WHERE folder NOT IN (SELECT DISTINCT folder FROM files)")
        dirty |= {r[0] for r in db.execute("SELECT folder FROM folders WHERE dirty = 1")}
        dirty |= {r[0] for r in db.execute(
            "SELECT DISTINCT folder FROM files WHERE folder NOT IN (SELECT folder FROM folders)")}
        for folder in sorted(dirty):
            self.rate_folder(folder)
        stats.folders += len(dirty)
        db.commit()
        self._collect_garbage()
        stats.seconds = time.monotonic() - t0
        self.publish(force=True)
        self._status("fertig", self._summary(stats), stats)
        return stats

    def _process(self, todo, found, valid, rated, ai_only, dirty, stats: RunStats, t0: float) -> None:
        from concurrent.futures import ThreadPoolExecutor

        if not todo:
            return
        db = self.db
        lock = threading.Lock()
        t_start = time.monotonic()

        rater = self.rater

        def job(rel: str):
            path, size, _mtime = found[rel]
            try:
                pid = content_id(path, size)
                with lock:
                    have = valid.get(pid)
                    need_ai = rater is not None and pid not in rated
                if have is not None and (self.preview_size <= 0 or have > 0):
                    # same content already analysed (unchanged, moved or copied)
                    if not need_ai:
                        return rel, pid, None, None, 0, None, None
                    img = _load_for_ai(path, self.dir / preview_rel(pid) if have else None)
                    return rel, pid, None, None, 0, rater.rate(img), None
                info, m, stored, img = _analyse_file(path, self.dir / preview_rel(pid), self.preview_size)
                return rel, pid, info, m, stored, (rater.rate(img) if need_ai else None), None
            except Exception as exc:  # noqa: BLE001 - unreadable file: note it and go on
                return rel, None, None, None, 0, None, exc

        # rate a folder as soon as all its photos are through, so that the results of
        # a long first run become usable folder by folder
        left: dict[str, int] = {}
        for rel in todo:
            left[folder_of(rel)] = left.get(folder_of(rel), 0) + 1

        def folder_done(rel: str) -> None:
            folder = folder_of(rel)
            left[folder] -= 1
            if left[folder] == 0 and folder in dirty:
                db.commit()
                self.rate_folder(folder)
                dirty.discard(folder)
                stats.folders += 1

        done = 0
        with ThreadPoolExecutor(max_workers=self.workers) as ex:
            # submit lazily so that a huge first run does not keep 30 000 futures around
            it = iter(todo)
            pending = {ex.submit(job, rel) for rel in _take(it, self.workers * 4)}
            while pending:
                fut = next(iter(_wait_first(pending)))
                pending.discard(fut)
                nxt = next(it, None)
                if nxt is not None:
                    pending.add(ex.submit(job, nxt))
                done += 1
                rel, pid, info, m, stored, air, exc = fut.result()
                path, size, mtime = found[rel]
                if exc is not None:
                    stats.failed += 1
                    if len(stats.errors) < 50:
                        stats.errors.append(f"{rel}: {exc}")
                    self.log(f"Nicht lesbar: {rel}: {exc}")
                    db.execute(
                        "INSERT OR REPLACE INTO files (rel, folder, size, mtime, id, error) VALUES (?,?,?,?,?,?)",
                        (rel, folder_of(rel), size, mtime, None, f"{type(exc).__name__}: {exc}"[:300]),
                    )
                    folder_done(rel)
                    continue
                if info is not None:
                    db.execute(
                        "INSERT OR REPLACE INTO photos VALUES (?,?,?,?,?,?,?)",
                        (pid, ANALYSIS_VERSION, info.width, info.height, _iso(info.taken),
                         json.dumps(asdict(m)), stored),
                    )
                    with lock:
                        valid[pid] = stored
                    stats.analysed += 1
                elif rel not in ai_only:
                    stats.reused += 1
                if air is not None:
                    from .ai import AI_VERSION, to_blob

                    db.execute("INSERT OR REPLACE INTO ai VALUES (?,?,?,?,?,?)",
                               (pid, AI_VERSION, air.aesthetic, air.junk, air.tag, to_blob(air.embedding)))
                    with lock:
                        rated.add(pid)
                    stats.rated += 1
                db.execute(
                    "INSERT OR REPLACE INTO files (rel, folder, size, mtime, id, error) VALUES (?,?,?,?,?,NULL)",
                    (rel, folder_of(rel), size, mtime, pid),
                )
                dirty.add(folder_of(rel))
                db.execute("INSERT INTO folders (folder, dirty) VALUES (?, 1) "
                           "ON CONFLICT(folder) DO UPDATE SET dirty = 1", (folder_of(rel),))
                folder_done(rel)
                if done % 50 == 0 or done == len(todo):
                    db.commit()
                if done % 100 == 0 or done == len(todo):
                    elapsed = time.monotonic() - t_start
                    rest = elapsed / done * (len(todo) - done)
                    msg = (f"{done}/{len(todo)} Fotos ({done / max(elapsed, 1e-6):.1f}/s), "
                           f"noch etwa {format_duration(rest)}")
                    self.log(msg)
                    self._status("läuft", msg, done=done, total=len(todo))
                if time.monotonic() - self._last_publish > self.publish_every:
                    db.commit()
                    self.publish()
        db.commit()

    # ------------------------------------------------------------------ folders
    def rate_folder(self, folder: str) -> None:
        """Rate the photos of one folder against each other and store the order in
        which they are worth picking (best and most varied first)."""
        from .selection import diverse_order

        db = self.db
        from .ai import AI_VERSION, from_blob

        rows = db.execute(
            "SELECT f.rel, p.width, p.height, p.taken, p.metrics, f.mtime, f.size, "
            "a.aesthetic, a.junk, a.tag, a.emb FROM files f JOIN photos p ON p.id = f.id "
            "LEFT JOIN ai a ON a.id = f.id AND a.version = ? "
            "WHERE f.folder = ? AND p.version = ? ORDER BY f.rel",
            (AI_VERSION, folder, ANALYSIS_VERSION),
        ).fetchall()
        if not rows:
            db.execute("DELETE FROM folders WHERE folder = ?", (folder,))
            return
        paths = [Path(r[0]) for r in rows]
        infos = {
            Path(r[0]): PhotoInfo(Path(r[0]), r[1], r[2], _from_iso(r[3]), r[5] or 0.0, r[6] or 0) for r in rows
        }
        metrics = [_with_ai(Metrics(**json.loads(r[4])), r[7], r[8], r[9]) for r in rows]
        qs = assess([infos[p] for p in paths], metrics)
        ratings = dict(zip(paths, qs))
        embeddings = {Path(r[0]): from_blob(r[10]) for r in rows if r[10]}
        order = diverse_order(paths, infos, ratings, embeddings)
        pick = {p: i + 1 for i, p in enumerate(order)}
        for p, q in ratings.items():
            flags = ",".join(k for k, v in (("unscharf", q.blurry), ("dunkel", q.dark), ("hell", q.bright),
                                            ("unerwuenscht", q.junk)) if v)
            db.execute(
                "UPDATE files SET score = ?, hints = ?, flags = ?, grp = ?, best = ?, pick = ? WHERE rel = ?",
                (q.score, "; ".join(q.hints), flags, q.group, int(q.best_in_group), pick[p], p.as_posix()),
            )
        taken = sorted(i.taken for i in infos.values() if i.taken)
        db.execute(
            "INSERT OR REPLACE INTO folders VALUES (?, ?, ?, ?, 0)",
            (folder, len(rows), _iso(taken[0]) if taken else None, _iso(taken[-1]) if taken else None),
        )

    # ------------------------------------------------------------------ housekeeping
    def _locate(self, found: dict[str, tuple[Path, int, float]], stats: RunStats) -> None:
        """Places from the GPS data: read once per photo (only the EXIF header,
        quick), assigned again from the stored position when the place directory
        changes."""
        from concurrent.futures import ThreadPoolExecutor

        from .places import GEO_VERSION, gazetteer, read_gps

        db = self.db
        have = {r[0]: (r[1], r[2], r[3]) for r in db.execute("SELECT id, version, lat, lon FROM geo")}
        paths: dict[str, Path] = {}
        for rel, pid in db.execute("SELECT rel, id FROM files WHERE id IS NOT NULL AND error IS NULL"):
            if rel in found and pid not in paths:
                paths[pid] = found[rel][0]
        read = [pid for pid in paths if pid not in have]
        again = [pid for pid, (v, _la, _lo) in have.items() if v != GEO_VERSION and pid in paths]
        if not read and not again:
            return
        if read:
            self._status("läuft", f"Lese Ortsangaben von {len(read)} Fotos …")
        try:
            gaz = gazetteer()
        except (OSError, ValueError, KeyError) as exc:
            self.log(f"Ortsverzeichnis nicht lesbar: {exc}")
            return

        def place_of(pos):
            if pos is None:
                return None
            p = gaz.place_of(*pos)
            return p.key() if p else None

        with_gps = 0
        for pid in again:
            _v, la, lo = have[pid]
            pos = (la, lo) if la is not None else None
            db.execute("UPDATE geo SET version = ?, place = ? WHERE id = ?", (GEO_VERSION, place_of(pos), pid))
        with ThreadPoolExecutor(self.workers) as ex:
            for n, (pid, pos) in enumerate(zip(read, ex.map(lambda q: read_gps(paths[q]), read)), 1):
                with_gps += pos is not None
                db.execute("INSERT OR REPLACE INTO geo VALUES (?, ?, ?, ?, ?)",
                           (pid, GEO_VERSION, pos[0] if pos else None, pos[1] if pos else None, place_of(pos)))
                if n % 2000 == 0:
                    db.commit()
        db.commit()
        stats.located = len(read)
        if read:
            self.log(f"Ortsangaben: {len(read)} Fotos gelesen, {with_gps} mit GPS-Position.")

    def _collect_garbage(self) -> None:
        """Forget analyses (and previews) of photos that no longer exist anywhere."""
        db = self.db
        orphans = [r[0] for r in db.execute(
            "SELECT id FROM photos WHERE id NOT IN (SELECT id FROM files WHERE id IS NOT NULL)")]
        for pid in orphans:
            try:
                (self.dir / preview_rel(pid)).unlink()
            except OSError:
                pass
            db.execute("DELETE FROM photos WHERE id = ?", (pid,))
        db.execute("DELETE FROM ai WHERE id NOT IN (SELECT id FROM photos)")
        db.execute("DELETE FROM geo WHERE id NOT IN (SELECT id FROM photos)")
        db.commit()

    def publish(self, force: bool = False) -> None:
        """Write the snapshot readers use (atomic replace)."""
        if not force and time.monotonic() - self._last_publish < 5:
            return
        self.db.commit()
        tmp = self.dir / (SNAPSHOT + ".tmp")
        try:
            tmp.unlink()
        except OSError:
            pass
        dst = sqlite3.connect(str(tmp))
        self.db.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")  # embeddings stay: the laptop searches with them (1 KB a photo)
        dst.commit()
        dst.execute("INSERT OR REPLACE INTO meta VALUES ('published', ?)", (_iso(datetime.now()),))
        dst.commit()
        dst.close()
        os.chmod(tmp, 0o644)
        os.replace(tmp, self.dir / SNAPSHOT)
        self._last_publish = time.monotonic()

    def _summary(self, s: RunStats) -> str:
        parts = [f"{s.found} Fotos", f"{s.analysed} analysiert"]
        if s.reused:
            parts.append(f"{s.reused} verschoben/kopiert erkannt")
        if s.rated:
            parts.append(f"{s.rated} mit KI bewertet")
        if s.located:
            parts.append(f"{s.located} Ortsangaben gelesen")
        if s.removed:
            parts.append(f"{s.removed} entfernt")
        if s.failed:
            parts.append(f"{s.failed} nicht lesbar")
        parts.append(f"{s.folders} Ordner bewertet")
        return ", ".join(parts) + f" ({format_duration(s.seconds)})"

    def _status(self, state: str, message: str, stats: RunStats | None = None, **extra) -> None:
        data = {"zustand": state, "meldung": message, "stand": _iso(datetime.now()), **extra}
        if stats is not None:
            data["lauf"] = {k: v for k, v in asdict(stats).items() if k != "errors"}
            data["fehler"] = stats.errors
        tmp = self.dir / (STATUS + ".tmp")
        try:
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
            os.chmod(tmp, 0o644)
            os.replace(tmp, self.dir / STATUS)
        except OSError:
            pass

    def close(self) -> None:
        self.db.close()


def _wait_first(futures):
    from concurrent.futures import FIRST_COMPLETED, wait

    done, _ = wait(futures, return_when=FIRST_COMPLETED)
    return done


def _take(it, n: int) -> list:
    out = []
    for x in it:
        out.append(x)
        if len(out) >= n:
            break
    return out


# ====================================================================== reader
@dataclass
class Entry:
    """What the archive knows about one photo."""

    rel: str
    size: int
    mtime: float
    width: int
    height: int
    taken: datetime | None
    metrics: Metrics | None
    preview: int  # long side of the stored preview (0 = none)
    pid: str
    score: float | None = None
    hints: str = ""
    flags: str = ""
    group: int | None = None
    best: bool = True
    pick: int | None = None
    aesthetic: float | None = None  # AI rating about 1..10 (None = not rated)
    tag: str = ""  # AI category, e.g. "Landschaft"
    junk: float | None = None  # probability of screenshot, document, …


@dataclass
class FolderEntry:
    folder: str
    photos: int
    first: datetime | None
    last: datetime | None
    rated: int = 0  # photos with AI rating

    @property
    def month(self) -> tuple[int, int] | None:
        return folder_month(self.folder, self.first)


MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
          "November", "Dezember"]
_DATED = re.compile(r"^(\d{2}|\d{4})[-_.](\d{2})(?:[-_.]\d{2})?(?:\D|$)")


def folder_month(folder: str, first: datetime | None = None) -> tuple[int, int] | None:
    """(year, month) of a folder: from its name ("26-10-24 Radtour", "2026-10 Urlaub"),
    else from the first capture date of its photos."""
    name = folder.rsplit("/", 1)[-1]
    m = _DATED.match(name)
    if m:
        y, mo = int(m.group(1)), int(m.group(2))
        if 1 <= mo <= 12:
            return (2000 + y if y < 100 else y), mo
    if first is not None:
        return first.year, first.month
    return None


# face filter: (key, label); sizes are fractions of the photo area
FACE_FILTERS = [
    ("", "Alle Fotos"),
    ("mit", "mit Gesichtern"),
    ("ohne", "ohne Gesichter"),
    ("portraet", "Porträt (großes Gesicht)"),
    ("gruppe", "Gruppe (ab 3 Gesichtern)"),
]
FACE_VISIBLE = 0.0015  # about 4 % × 4 %: a face one notices, not a stranger far behind
FACE_PORTRAIT = 0.03  # about 17 % × 17 %


def face_kinds(m: Metrics | None) -> set[str] | None:
    """Which face filters a photo passes (None if it has not been analysed)."""
    if m is None:
        return None
    areas = [f[2] * f[3] for f in (m.faces or [])]
    visible = [a for a in areas if a >= FACE_VISIBLE]
    kinds = {""}
    if visible:
        kinds.add("mit")
    if not areas:
        kinds.add("ohne")
    if visible and max(visible) >= FACE_PORTRAIT and len(visible) <= 2:
        kinds.add("portraet")
    if len(visible) >= 3:
        kinds.add("gruppe")
    return kinds


@dataclass
class Choice:
    """Result of :meth:`Archive.choose`."""

    entries: list  # the photos to show, in order
    matching: int  # photos passing the filters
    total: int  # photos in the folders
    unrated: int = 0  # left out by the minimum grade because they have no AI rating
    unsearched: int = 0  # left out by a search because the NAS has no embedding for them
    tags: dict = field(default_factory=dict)  # category -> count (in the folders)
    faces: dict = field(default_factory=dict)  # face filter key -> count (in the folders)


SHAPE_FILTERS = (("", "Alle Formate"), ("hoch", "Nur Hochformat"), ("quer", "Nur Querformat"))


def _has_shape(e: Entry, shape: str) -> bool:
    """Portrait or landscape, as the photo is shown (EXIF rotation applied)."""
    if shape == "hoch":
        return e.height > e.width
    if shape == "quer":
        return e.width > e.height
    return True


class Archive:
    """Read access to an archive from the laptop (local copy of the snapshot).

    The snapshot is copied over the network (tens of MB). That never happens
    while holding the lock the queries use, and a periodic refresh copies in
    the background: the program must not stand still while the NAS publishes
    a new state (every 15 minutes during an analysis)."""

    def __init__(self, root: Path, cache_dir: Path | None = None, wait: bool = True):
        """``wait``: fetch a newer snapshot before returning. Otherwise that
        happens in the background and the copy of an earlier session is used
        meanwhile – without one, the first copy is always waited for (reading
        every photo over the network instead would be slower still)."""
        self.root = Path(root)
        if cache_dir is None:
            base = os.environ.get("XDG_CACHE_HOME") or os.path.join(Path.home(), ".cache")
            cache_dir = Path(base) / "collagen" / "archiv"
        cache_dir.mkdir(parents=True, exist_ok=True)
        tag = hashlib.sha1(str(self.root).encode()).hexdigest()[:16]
        self.local = cache_dir / f"{tag}.sqlite"
        self._lock = threading.RLock()
        self._db: sqlite3.Connection | None = None
        self._stamp: tuple | None = None
        self._checked = 0.0
        self._favourites: dict[str, int] | None = None
        self._fav_local = cache_dir / f"{tag}-favoriten.json"
        self._copying: threading.Thread | None = None
        self.generation = 0  # counts the snapshots taken over (to notice a background copy)
        for old in cache_dir.glob(f"{self.local.name}.*.tmp"):  # copies interrupted by the end of a program
            try:
                if time.time() - old.stat().st_mtime > 600:
                    old.unlink()
            except OSError:
                pass
        if self.local.exists():  # copy of an earlier session: usable at once
            self._open_local()
        self.refresh(force=True, wait=wait or self._db is None)

    @staticmethod
    def is_archive(root: Path) -> bool:
        return (Path(root) / DIR / SNAPSHOT).is_file()

    # ------------------------------------------------------------------ snapshot
    def refresh(self, force: bool = False, wait: bool | None = None) -> bool:
        """Copy the snapshot again if the analyser published a new one.

        ``force``: check now (otherwise at most once a minute). ``wait``: copy
        before returning (default: when forced) – else in a background thread.
        Returns True if the data changed (always False in the background)."""
        if wait is None:
            wait = force
        with self._lock:
            now = time.monotonic()
            if not force and now - self._checked < 60:
                return False
            self._checked = now
        remote = self.root / DIR / SNAPSHOT
        try:
            st = remote.stat()
        except OSError:
            return False
        stamp = (st.st_size, st.st_mtime_ns)
        with self._lock:
            if stamp == self._stamp and self._db is not None:
                return False
            running = self._copying is not None and self._copying.is_alive()
            if not wait:
                if not running:
                    self._copying = threading.Thread(target=self._copy, args=(remote, stamp), daemon=True,
                                                     name="archiv-kopie")
                    self._copying.start()
                return False
        if running:
            self._copying.join()
            with self._lock:
                if stamp == self._stamp and self._db is not None:
                    return True
        return self._copy(remote, stamp)

    def _copy(self, remote: Path, stamp: tuple[int, int]) -> bool:
        """Copy the snapshot (slow, over the network: without the lock) and switch to it."""
        tmp = self.local.with_name(f"{self.local.name}.{threading.get_ident()}.tmp")
        try:
            shutil.copyfile(remote, tmp)
            # the copy gets the time of the NAS file as it was before copying: if the NAS
            # published again meanwhile, the next check notices that
            os.utime(tmp, ns=(stamp[1], stamp[1]))
        except OSError:
            tmp.unlink(missing_ok=True)
            return False
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None
            try:
                os.replace(tmp, self.local)
            except OSError:
                tmp.unlink(missing_ok=True)
            self._open_local()
        return True

    def _open_local(self) -> None:
        with self._lock:
            try:
                st = self.local.stat()
                self._db = sqlite3.connect(f"file:{self.local}?mode=ro", uri=True, check_same_thread=False)
                self._stamp = (st.st_size, st.st_mtime_ns)
                self.generation += 1
            except (OSError, sqlite3.Error):
                self._db, self._stamp = None, None

    def copying(self) -> bool:
        """A newer snapshot is being copied in the background."""
        t = self._copying
        return t is not None and t.is_alive()

    def _query(self, sql: str, args=()) -> list:
        with self._lock:
            if self._db is None:
                return []
            try:
                return self._db.execute(sql, args).fetchall()
            except sqlite3.Error:
                return []

    def published(self) -> datetime | None:
        rows = self._query("SELECT value FROM meta WHERE key = 'published'")
        return _from_iso(rows[0][0]) if rows else None

    def status(self) -> dict:
        try:
            return json.loads((self.root / DIR / STATUS).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    # ------------------------------------------------------------------ photos
    _FROM = "files f JOIN photos p ON p.id = f.id LEFT JOIN ai a ON a.id = f.id"
    _COLS = ("f.rel, f.size, f.mtime, p.width, p.height, p.taken, p.metrics, p.preview, p.id, p.version, "
             "f.score, f.hints, f.flags, f.grp, f.best, f.pick, a.aesthetic, a.junk, a.tag, a.version")

    def _entry(self, r) -> Entry:
        from .ai import AI_VERSION

        has_ai = r[19] == AI_VERSION
        aes, junk, tag = (r[16], r[17], r[18] or "") if has_ai else (None, None, "")
        metrics = None
        if r[6] and r[9] == ANALYSIS_VERSION:
            metrics = _with_ai(Metrics(**json.loads(r[6])), aes, junk, tag)
        return Entry(r[0], r[1], r[2], r[3], r[4], _from_iso(r[5]), metrics, r[7] or 0, r[8],
                     r[10], r[11] or "", r[12] or "", r[13], bool(r[14]) if r[14] is not None else True, r[15],
                     aes, tag, junk)

    def entry(self, path: Path, st: os.stat_result | None = None) -> Entry | None:
        """The entry for ``path`` if the archive has it for the file as it is now."""
        try:
            rel = rel_key(self.root, Path(path))
        except ValueError:
            return None
        rows = self._query(f"SELECT {self._COLS} FROM {self._FROM} WHERE f.rel = ?", (rel,))
        if not rows:
            return None
        e = self._entry(rows[0])
        try:
            st = st or os.stat(path)
        except OSError:
            return None
        if st.st_size != e.size or abs(st.st_mtime - e.mtime) > MTIME_TOLERANCE:
            return None  # changed since the analysis
        return e

    def preview_path(self, e: Entry) -> Path | None:
        if not e.preview:
            return None
        p = self.root / DIR / preview_rel(e.pid)
        return p

    def ai_count(self) -> int:
        """Photos with an AI rating of the current version."""
        from .ai import AI_VERSION

        rows = self._query("SELECT COUNT(*) FROM files f JOIN ai a ON a.id = f.id WHERE a.version = ?",
                           (AI_VERSION,))
        return rows[0][0] if rows else 0

    def place_count(self) -> int:
        """Photos with a place (from their GPS position)."""
        rows = self._query("SELECT COUNT(*) FROM files f JOIN geo g ON g.id = f.id WHERE g.place IS NOT NULL")
        return rows[0][0] if rows else 0

    def places(self, folders: list[str]) -> dict[str, str]:
        """{rel: place key} (see :class:`.places.Place`) of the photos in ``folders``
        that have a GPS position. Empty for archives of an older NAS version."""
        out: dict[str, str] = {}
        for i in range(0, len(folders), 200):
            part = folders[i:i + 200]
            rows = self._query(
                "SELECT f.rel, g.place FROM files f JOIN geo g ON g.id = f.id "
                f"WHERE g.place IS NOT NULL AND f.folder IN ({','.join('?' * len(part))})", tuple(part))
            out.update(rows)
        return out

    def folders(self) -> list[FolderEntry]:
        from .ai import AI_VERSION

        rows = self._query(
            "SELECT d.folder, d.photos, d.first, d.last, "
            "(SELECT COUNT(*) FROM files f JOIN ai a ON a.id = f.id WHERE f.folder = d.folder AND a.version = ?) "
            "FROM folders d WHERE d.photos > 0 ORDER BY d.folder", (AI_VERSION,))
        return [FolderEntry(r[0], r[1], _from_iso(r[2]), _from_iso(r[3]), r[4] or 0) for r in rows]

    def folder_entries(self, folder: str) -> list[Entry]:
        """Photos of ``folder``, in the order worth picking (best and most varied first)."""
        rows = self._query(
            f"SELECT {self._COLS} FROM {self._FROM} WHERE f.folder = ? "
            "ORDER BY f.pick IS NULL, f.pick, f.rel",
            (folder,),
        )
        return [self._entry(r) for r in rows]

    def best(self, folder: str, n: int, favourites_first: bool = True) -> list[Entry]:
        """The ``n`` photos worth picking from ``folder``; own favourites come first."""
        entries = self.folder_entries(folder)
        if favourites_first:
            fav = self.favourites()
            entries = [e for e in entries if fav.get(e.rel, 0) >= 0]  # hidden ones never
            entries.sort(key=lambda e: 0 if fav.get(e.rel, 0) > 0 else 1)  # stable: keeps the rank order
        return entries[:n]

    def choose(
        self,
        entries: list[Entry],
        n: int,
        min_grade: float | None = None,
        tag: str = "",
        faces: str = "",
        show_junk: bool = False,
        show_hidden: bool = False,
        across: bool = False,
        relevance: dict[str, float] | None = None,
        min_relevance: float = 0.0,
        only: set[str] | None = None,
        shape: str = "",
    ) -> Choice:
        """Filter ``entries`` (of one or several folders) and pick the ``n`` to show.

        - ``min_grade``: only photos with an AI grade (1..10) at least this high
        - ``tag``: only this AI category
        - ``faces``: a key of :data:`FACE_FILTERS` (with faces, without, portrait, group)
        - screenshots, documents & co. and hidden photos only on request
        - favourites always come first (and are not dropped by the grade)
        - ``across``: entries of several folders; they are ranked against each
          other (best and most varied, spread over the days), otherwise the
          folder's own order from the NAS is kept.
        - ``relevance``: a free-text search ({rel: relevance}, see
          :mod:`.search`): only photos with at least ``min_relevance``, the most
          relevant first. Screenshots & co. are not left out then: the search
          says what is wanted.
        - ``only``: only these photos (e.g. those taken at a place)
        - ``shape``: a key of :data:`SHAPE_FILTERS` (only portrait or landscape photos;
          square ones count as neither)
        """
        fav = self.favourites()
        tags: dict[str, int] = {}
        face_counts: dict[str, int] = {}
        kinds_of: dict[str, set[str] | None] = {}
        for e in entries:
            if e.tag:
                tags[e.tag] = tags.get(e.tag, 0) + 1
            kinds = kinds_of[e.rel] = face_kinds(e.metrics)
            for k in kinds or ():
                face_counts[k] = face_counts.get(k, 0) + 1
        keep, unrated, unsearched = [], 0, 0
        for e in entries:
            mark = fav.get(e.rel, 0)
            if mark < 0 and not show_hidden:
                continue
            if only is not None and e.rel not in only:
                continue
            if relevance is not None:
                r = relevance.get(e.rel)
                if r is None:
                    unsearched += 1
                    continue
                if r < min_relevance:
                    continue
            if tag and e.tag != tag:
                continue
            if faces and faces not in (kinds_of[e.rel] or ()):
                continue
            if shape and not _has_shape(e, shape):
                continue
            if mark <= 0:
                if not show_junk and relevance is None and (e.junk or 0.0) >= 0.5:
                    continue
                if min_grade is not None:
                    if e.aesthetic is None:
                        unrated += 1
                        continue
                    if e.aesthetic < min_grade:
                        continue
            keep.append(e)
        tags = dict(sorted(tags.items(), key=lambda kv: -kv[1]))
        if relevance is not None:
            keep.sort(key=lambda e: -relevance[e.rel])
            return Choice(keep[:n], len(keep), len(entries), unrated, unsearched, tags, face_counts)
        favs = [e for e in keep if fav.get(e.rel, 0) > 0]
        rest = [e for e in keep if fav.get(e.rel, 0) <= 0]
        need = max(0, n - len(favs))
        if across and len(rest) > need:
            rest = _rank_across(rest, need)
        else:
            rest = rest[:need]
        return Choice((favs + rest)[:max(n, len(favs))], len(keep), len(entries), unrated, unsearched, tags,
                      face_counts)

    def embeddings(self, folders: list[str]) -> dict[str, np.ndarray]:
        """{rel: CLIP embedding} of the photos in ``folders`` (for the search).
        Empty if the NAS publishes none (older version) or has not rated them yet."""
        return self._embeddings("f.folder", folders)

    def embeddings_of(self, rels: list[str]) -> dict[str, np.ndarray]:
        """{rel: CLIP embedding} of single photos (examples for "find similar")."""
        return self._embeddings("f.rel", rels)

    def _embeddings(self, column: str, keys: list[str]) -> dict[str, np.ndarray]:
        from .ai import AI_VERSION, from_blob

        out = {}
        for i in range(0, len(keys), 200):
            part = keys[i:i + 200]
            rows = self._query(
                "SELECT f.rel, a.emb FROM files f JOIN ai a ON a.id = f.id "
                f"WHERE a.version = ? AND a.emb IS NOT NULL AND {column} IN ({','.join('?' * len(part))})",
                (AI_VERSION, *part))
            for rel, blob in rows:
                e = from_blob(blob)
                if e is not None and e.shape == (512,):
                    out[rel] = e
        return out

    def has_embeddings(self) -> bool:
        return bool(self._query("SELECT 1 FROM ai WHERE emb IS NOT NULL LIMIT 1"))

    def entries_in(self, folders: list[str]) -> list[Entry]:
        out: list[Entry] = []
        for f in folders:
            out.extend(self.folder_entries(f))
        return out

    def path_of(self, rel: str) -> Path:
        return self.root / rel

    # ------------------------------------------------------------------ favourites
    def favourites(self) -> dict[str, int]:
        """{rel: 1 (favourite) or -1 (hidden)}; kept next to the archive so that it
        survives a new laptop (a local copy is used if the share is read-only)."""
        if self._favourites is None:
            data = {}
            for src in (self.root / DIR / FAVOURITES, self._fav_local):
                try:
                    data = json.loads(src.read_text(encoding="utf-8")).get("fotos", {})
                    break
                except (OSError, ValueError, AttributeError):
                    continue
            self._favourites = {k: int(v) for k, v in data.items() if v in (1, -1)}
        return self._favourites

    def set_favourite(self, rel: str, value: int) -> None:
        fav = self.favourites()
        if value:
            fav[rel] = value
        else:
            fav.pop(rel, None)
        text = json.dumps({"fotos": fav}, ensure_ascii=False, indent=1, sort_keys=True)
        for dst in (self.root / DIR / FAVOURITES, self._fav_local):
            try:
                tmp = dst.with_name(dst.name + ".tmp")
                tmp.write_text(text, encoding="utf-8")
                os.replace(tmp, dst)
            except OSError:
                continue


def _rank_across(entries: list[Entry], n: int) -> list[Entry]:
    """The ``n`` best and most varied of photos from several folders.

    The score of a folder is relative to that folder; across folders the absolute
    AI grade counts as well, so that a beautiful day beats a dull one. Photos taken
    close together (same day, same tour) and look-alikes are spread out."""
    from .analysis import Quality
    from .selection import diverse_order

    paths, infos, ratings = [], {}, {}
    for e in entries:
        p = Path(e.rel)
        paths.append(p)
        infos[p] = PhotoInfo(p, e.width, e.height, e.taken, e.mtime, e.size)
        score = e.score if e.score is not None else 50.0
        if e.aesthetic is not None:
            score = 0.5 * score + 50 * min(1.0, max(0.0, (e.aesthetic - 3.5) / 3.0))
        if e.metrics is not None:
            ratings[p] = Quality(e.metrics, score, "unscharf" in e.flags, "dunkel" in e.flags, "hell" in e.flags,
                                 e.group, 2 if e.group is not None else 1, e.best,
                                 junk="unerwuenscht" in e.flags)
    order = diverse_order(paths, infos, ratings, limit=n)
    by_rel = {e.rel: e for e in entries}
    return [by_rel[p.as_posix()] for p in order]


# ====================================================================== lookup
_archives: dict[Path, Archive] = {}
_roots: dict[Path, tuple[float, Path | None]] = {}
_lookup_lock = threading.Lock()
ROOT_TTL = 120.0  # seconds a "no archive here" answer is trusted


def disabled() -> bool:
    return bool(os.environ.get("COLLAGEN_KEIN_ARCHIV"))


def find_root(folder: Path) -> Path | None:
    """The archive root at or above ``folder`` (where ``.collagen/archiv.sqlite`` is)."""
    folder = Path(folder)
    now = time.monotonic()
    with _lookup_lock:
        hit = _roots.get(folder)
        if hit is not None and (hit[1] is not None or now - hit[0] < ROOT_TTL):
            return hit[1]
    root = None
    for d in (folder, *folder.parents):
        if (d / DIR / SNAPSHOT).is_file():
            root = d
            break
    with _lookup_lock:
        _roots[folder] = (now, root)
    return root


def archive_for(path: Path) -> Archive | None:
    """The archive a photo belongs to, or None."""
    if disabled():
        return None
    root = find_root(Path(path).parent)
    if root is None:
        return None
    with _lookup_lock:
        a = _archives.get(root)
    if a is None:
        try:
            a = Archive(root, wait=False)  # never wait for the network here (called while opening photos)
        except (OSError, sqlite3.Error):
            return None
        with _lookup_lock:
            a = _archives.setdefault(root, a)
    else:
        a.refresh()
    return a


def open_archive(root: Path, wait: bool = True) -> Archive:
    """The archive at ``root``, with the newest snapshot (``wait=False``: a newer
    snapshot is fetched in the background if there is already a local copy)."""
    root = Path(root)
    with _lookup_lock:
        a = _archives.get(root)
    if a is None:
        a = Archive(root, wait=wait)
        with _lookup_lock:
            a = _archives.setdefault(root, a)
    else:
        a.refresh(force=True, wait=wait or a._db is None)
    return a


def lookup(path: Path, st: os.stat_result | None = None) -> tuple[Archive, Entry] | None:
    a = archive_for(path)
    if a is None:
        return None
    e = a.entry(path, st)
    return (a, e) if e is not None else None


def forget_archives() -> None:
    """Drop cached archives (tests)."""
    with _lookup_lock:
        _archives.clear()
        _roots.clear()


__all__ = [
    "Archive",
    "ArchiveAnalyzer",
    "Entry",
    "FolderEntry",
    "PREVIEW_SIZE",
    "Quality",
    "content_id",
    "find_root",
    "lookup",
    "open_archive",
]
