"""Project state and the JSON project file (photos referenced by path, never copied)."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from .adjust import Adjust
from .layout import Cell, Layout, LayoutRequest, Rect, Thresholds
from .mounts import relocate
from .photos import PhotoInfo, read_info, scan_folder, sort_photos
from .profiles import Profile, lidl_a3_portrait
from .render import Crop, Style, content_area
from .shapes import ShapeSpec

FILE_VERSION = 1
FILE_SUFFIX = ".collagen"


@dataclass
class ProjectCell:
    rect: Rect
    path: Path
    angle: float = 0.0


@dataclass
class Project:
    profile: Profile = field(default_factory=lidl_a3_portrait)
    style: Style = field(default_factory=Style)
    photos: list[Path] = field(default_factory=list)  # pool, in display order
    excluded: set[Path] = field(default_factory=set)  # in the pool but not in the collage
    dismissed: set[Path] = field(default_factory=set)  # taken out of the pool: a watched folder must not bring them back
    focus: set[Path] = field(default_factory=set)  # main photos ("Hauptbild")
    cells: list[ProjectCell] = field(default_factory=list)
    crops: dict[Path, Crop] = field(default_factory=dict)
    captions: dict[Path, str] = field(default_factory=dict)  # polaroid captions
    adjusts: dict[Path, Adjust] = field(default_factory=dict)  # corrections per photo
    trims: dict[Path, tuple[float, float, float, float]] = field(default_factory=dict)  # "Zuschneiden": (x0, y0, x1, y1), 0..1
    locked: set[Path] = field(default_factory=set)  # photos whose cell keeps its place
    layout_kind: str = "auto"
    layout_label: str = ""
    frame: str = "plain"  # of the applied layout
    shape: ShapeSpec | None = None  # of the applied layout
    shape_box: Rect | None = None
    shape_spec: ShapeSpec = field(default_factory=ShapeSpec)  # chosen for "Form"
    max_angle: float = 10.0
    columns: int = 0  # fixed column count for the grid, 0 = automatic
    layout_key: list | None = None  # page geometry the cells were computed for
    seed: int = 0
    variant: int = 0
    order: str = "date"
    keep_order: bool = False
    watch_folder: Path | None = None  # first folder (names the export)
    more_folders: list[Path] = field(default_factory=list)  # further folders in the pool
    thresholds: Thresholds = field(default_factory=Thresholds)
    quality: int = 95

    # ------------------------------------------------------------ folders
    def folders(self) -> list[Path]:
        """All folders whose photos are in the pool (and are watched)."""
        return ([self.watch_folder] if self.watch_folder else []) + [f for f in self.more_folders if f != self.watch_folder]

    def add_folder(self, folder: Path) -> None:
        if self.watch_folder is None:
            self.watch_folder = folder
        elif folder != self.watch_folder and folder not in self.more_folders:
            self.more_folders.append(folder)

    # ------------------------------------------------------------ photos
    def active_photos(self) -> list[Path]:
        return [p for p in self.photos if p not in self.excluded]

    def add_photos(
        self,
        paths: list[Path],
        infos: dict[Path, PhotoInfo],
        scores: dict[Path, float] | None = None,
        use: bool = True,
    ) -> list[Path]:
        """Add new photos to the pool (keeping the chosen order); returns those added.

        With ``use=False`` they only appear in the pool, not in the collage."""
        known = set(self.photos)
        added = [Path(p) for p in paths if Path(p) not in known]
        self.photos.extend(added)
        self.dismissed -= set(added)  # added again on purpose
        if not use:
            self.excluded.update(added)
        self.resort(infos, scores)
        return added

    def remove_photos(self, paths: list[Path]) -> None:
        gone = set(paths)
        self.photos = [p for p in self.photos if p not in gone]
        self.excluded -= gone
        self.focus -= gone
        self.locked -= gone
        for p in gone:
            self.crops.pop(p, None)
            self.captions.pop(p, None)
            self.adjusts.pop(p, None)
            self.trims.pop(p, None)
        self.cells = [c for c in self.cells if c.path not in gone]

    def unused_photos(self) -> list[Path]:
        """Photos in the pool that are not in the collage."""
        used = {c.path for c in self.cells}
        return [p for p in self.photos if p in self.excluded and p not in used]

    def remove_unused(self) -> list[Path]:
        """Take every photo out of the pool that is not in the collage; the
        files stay where they are and a watched folder does not add them again."""
        gone = self.unused_photos()
        self.remove_photos(gone)
        self.dismissed.update(gone)
        return gone

    def resort(self, infos: dict[Path, PhotoInfo], scores: dict[Path, float] | None = None) -> None:
        """Sort the pool by the chosen order; ``"quality"`` needs ``scores``."""
        known = [infos[p] for p in self.photos if p in infos]
        unknown = [p for p in self.photos if p not in infos]
        if self.order == "quality":
            scores = scores or {}
            ordered = sorted(known, key=lambda i: (-scores.get(i.path, -1.0), i.path.name.lower()))
        else:
            ordered = sort_photos(known, self.order)
        self.photos = [i.path for i in ordered] + unknown

    # ------------------------------------------------------------ layout
    def layout_request(self, infos: dict[Path, PhotoInfo], faces: dict[Path, list] | None = None) -> tuple[LayoutRequest, list[Path]]:
        paths = [p for p in self.active_photos() if p in infos]
        infos = {p: self.trimmed(infos[p]) for p in paths}
        faces = {p: self.trimmed_faces(p, faces.get(p)) for p in paths} if faces else faces
        focus_idx = {i for i, p in enumerate(paths) if p in self.focus}
        req = LayoutRequest(
            aspects=[infos[p].aspect for p in paths],
            pixel_sizes=[(infos[p].width, infos[p].height) for p in paths],
            area=content_area(self.profile, self.style),
            gap=self.style.gap_mm,
            border=self.style.border_mm,
            zones=self.profile.zones,
            focus=focus_idx,
            thresholds=self.thresholds,
            keep_order=self.keep_order,
            shape=self.shape_spec,
            max_angle=self.max_angle,
            columns=(self.columns or None) if self.layout_kind == "grid" else None,
            faces=[faces.get(p, []) for p in paths] if faces and self.style.smart_crop else None,
            fixed=self.fixed_cells(paths),
        )
        return req, paths

    def fixed_cells(self, paths: list[Path]) -> list:
        """Locked cells that still fit the page: (index into ``paths``, rect, angle)."""
        if not self.locked:
            return []
        a = content_area(self.profile, self.style)
        index = {p: i for i, p in enumerate(paths)}
        out = []
        for c in self.cells:
            r = c.rect
            inside = r.x >= a.x - 0.5 and r.y >= a.y - 0.5 and r.x + r.w <= a.x + a.w + 0.5 and r.y + r.h <= a.y + a.h + 0.5
            if c.path in self.locked and c.path in index and inside:
                out.append((index[c.path], r, c.angle))
        return out

    def adjust_for(self, path: Path) -> Adjust | None:
        """Effective correction of a photo: the collage-wide one plus its own."""
        a = self.style.adjust.combine(self.adjusts.get(path))
        return None if a.neutral else a

    def crop_for(self, path: Path, cell_aspect: float, info: PhotoInfo | None, faces: list | None = None) -> Crop:
        """The crop actually shown: the one set by hand, else the smart crop around
        the faces (if enabled), else centred. ``info`` and ``faces`` are those of the
        whole photo; the crop refers to the trimmed section, if there is one."""
        crop = self.crops.get(path)
        if crop is not None:
            return crop
        faces = self.trimmed_faces(path, faces)
        if not faces or info is None or not self.style.smart_crop:
            return Crop()
        from .faces import auto_crop

        info = self.trimmed(info)
        return auto_crop(info.width, info.height, cell_aspect, faces)

    # ------------------------------------------------------------ trimming ("Zuschneiden")
    def trimmed(self, info: PhotoInfo) -> PhotoInfo:
        """The info the collage works with: the trimmed section of the photo, if any."""
        return info.trimmed(self.trims.get(info.path))

    def trimmed_faces(self, path: Path, faces: list | None) -> list | None:
        """Face boxes relative to the trimmed section (faces cut off are dropped)."""
        trim = self.trims.get(path)
        if trim is None or not faces:
            return faces
        x0, y0, x1, y1 = trim
        w, h = x1 - x0, y1 - y0
        out = []
        for f in faces:
            fx, fy, fw, fh, *rest = f
            cx, cy = fx + fw / 2, fy + fh / 2
            if x0 <= cx <= x1 and y0 <= cy <= y1:  # the face is (mostly) in the section
                out.append([(fx - x0) / w, (fy - y0) / h, fw / w, fh / h, *rest])
        return out

    def set_trim(self, path: Path, trim: tuple[float, float, float, float] | None) -> None:
        """Trim a photo to (x0, y0, x1, y1) (0..1), None: the whole photo again.
        The crop set by hand belonged to the old section: it goes."""
        if trim is not None:
            x0, y0, x1, y1 = (min(1.0, max(0.0, v)) for v in trim)
            if x1 - x0 < 0.02 or y1 - y0 < 0.02:
                return
            trim = (round(x0, 5), round(y0, 5), round(x1, 5), round(y1, 5))
            if trim == (0.0, 0.0, 1.0, 1.0):
                trim = None
        if trim is None:
            self.trims.pop(path, None)
        else:
            self.trims[path] = trim
        self.crops.pop(path, None)

    def geometry_key(self) -> list:
        """What the cell positions depend on besides the photos: page size, zones,
        margin and gap. Used to notice that a calendar page needs a new layout
        after the shared format or style changed."""
        a = content_area(self.profile, self.style)
        zones = [[z.kind, round(z.x, 2), round(z.y, 2), round(z.w, 2), round(z.h, 2)] for z in self.profile.zones]
        return [[round(a.x, 2), round(a.y, 2), round(a.w, 2), round(a.h, 2)], round(self.style.gap_mm, 2), zones]

    def needs_relayout(self) -> bool:
        """True if the cells no longer fit the page geometry, or photos are meant
        for the collage but no layout exists yet."""
        if not self.cells:
            return bool(self.active_photos())
        return self.layout_key is not None and self.layout_key != self.geometry_key()

    def cell_dpis(self, infos: dict[Path, PhotoInfo]) -> list[float]:
        """Effective print resolution of every cell whose photo is known."""
        from .layout import cell_dpi

        out = []
        for c in self.cells:
            info = infos.get(c.path)
            if info is not None:
                info = self.trimmed(info)
                zoom = self.crops[c.path].zoom if c.path in self.crops else 1.0  # smart crops never zoom
                out.append(cell_dpi(info.width, info.height, c.rect, self.style.border_mm, zoom, frame=self.frame))
        return out

    def relayout(self, infos: dict[Path, PhotoInfo], faces: dict[Path, list] | None = None) -> None:
        """Recompute the cells synchronously with the stored kind, seed and variant."""
        from .layout import suggest

        req, paths = self.layout_request(infos, faces)
        if not paths:
            self.cells = []
            return
        layouts = suggest(req, self.layout_kind, self.seed, 8)
        if layouts:
            self.variant = min(self.variant, len(layouts) - 1)
            self.apply_layout(layouts[self.variant], paths)

    def apply_layout(self, layout: Layout, paths: list[Path]) -> None:
        self.cells = [ProjectCell(c.rect, paths[c.photo], c.angle) for c in layout.cells]
        self.locked &= {c.path for c in self.cells}
        self.layout_label = layout.label
        self.frame = layout.frame
        self.shape = layout.shape
        self.shape_box = layout.shape_box
        self.layout_key = self.geometry_key()

    def render_inputs(
        self, infos: dict[Path, PhotoInfo], faces: dict[Path, list] | None = None
    ) -> tuple[Layout, list[PhotoInfo], dict[int, Crop]]:
        """Translate the project into arguments for :func:`render.render`
        (with smart crops for cells whose crop was not set by hand)."""
        cells = [c for c in self.cells if c.path in infos]
        photos = [self.trimmed(infos[c.path]) for c in cells]
        layout = Layout(
            "custom",
            [Cell(c.rect, i, c.angle, self.captions.get(c.path, ""), self.adjust_for(c.path) or Adjust())
             for i, c in enumerate(cells)],
            label=self.layout_label,
            frame=self.frame,
            shape=self.shape,
            shape_box=self.shape_box,
        )
        from .layout import photo_area

        crops = {}
        for i, c in enumerate(cells):
            aspect = photo_area(c.rect, self.style.border_mm, self.frame).aspect
            crop = self.crop_for(c.path, aspect, infos[c.path], (faces or {}).get(c.path))
            if crop != Crop():
                crops[i] = crop
        return layout, photos, crops

    def swap_cells(self, a: int, b: int) -> None:
        if a == b:
            return
        pa, pb = self.cells[a].path, self.cells[b].path
        la, lb = pa in self.locked, pb in self.locked
        self.cells[a].path, self.cells[b].path = pb, pa
        # a lock belongs to the place, not to the photo
        self.locked -= {pa, pb}
        if la:
            self.locked.add(pb)
        if lb:
            self.locked.add(pa)

    def shared_line(self, a: int, b: int, tol: float = 0.5) -> tuple[bool, list[int]] | None:
        """The row (or column) that cells a and b share: (vertical, indices from a to b in
        reading order). A row are unrotated cells with the same top and bottom edge, with
        nothing else in between. None if a and b do not share one."""
        n = len(self.cells)
        if a == b or not (0 <= a < n and 0 <= b < n):
            return None
        ra, rb = self.cells[a].rect, self.cells[b].rect
        for vertical in (False, True):
            def span(r: Rect) -> tuple[float, float]:  # across the line
                return (r.x, r.w) if vertical else (r.y, r.h)

            def along(r: Rect) -> tuple[float, float]:
                return (r.y, r.h) if vertical else (r.x, r.w)

            sa = span(ra)
            if abs(sa[0] - span(rb)[0]) > tol or abs(sa[1] - span(rb)[1]) > tol:
                continue
            band = [
                i for i, c in enumerate(self.cells)
                if abs(c.angle) < 0.01 and abs(span(c.rect)[0] - sa[0]) <= tol and abs(span(c.rect)[1] - sa[1]) <= tol
            ]
            if a not in band or b not in band:
                continue
            band.sort(key=lambda i: along(self.cells[i].rect)[0])
            ia, ib = band.index(a), band.index(b)
            seg = band[min(ia, ib) : max(ia, ib) + 1]
            # nothing else may reach into the stretch between them
            r0, r1 = along(self.cells[seg[0]].rect), along(self.cells[seg[-1]].rect)
            lo, hi = r0[0], r1[0] + r1[1]
            for i, c in enumerate(self.cells):
                if i in seg:
                    continue
                s, al = span(c.rect), along(c.rect)
                if s[0] < sa[0] + sa[1] - tol and s[0] + s[1] > sa[0] + tol and al[0] < hi - tol and al[0] + al[1] > lo + tol:
                    break
            else:
                return vertical, seg
        return None

    def move_plan(self, src: int, dst: int, after: bool) -> tuple[bool, list[int], list[int]] | None:
        """(vertical, cells of the stretch in place order, their new order) for move_cell,
        or None if nothing would move."""
        line = self.shared_line(src, dst)
        if line is None:
            return None
        vertical, seg = line
        order = [i for i in seg if i != src]
        order.insert(order.index(dst) + (1 if after else 0), src)
        return None if order == seg else (vertical, seg, order)

    def move_cell(self, src: int, dst: int, after: bool) -> bool:
        """Move cell src in front of (or after) cell dst in the row or column they share.
        Every cell keeps its size, the ones in between move up; the gaps stay. Returns
        False (and changes nothing) if they share no row or column or the order stays."""
        plan = self.move_plan(src, dst, after)
        if plan is None:
            return False
        vertical, seg, order = plan
        rects = [self.cells[i].rect for i in seg]
        if vertical:
            gaps = [rects[j + 1].y - (rects[j].y + rects[j].h) for j in range(len(rects) - 1)] + [0.0]
            pos = rects[0].y
            for i, g in zip(order, gaps):
                r = self.cells[i].rect
                self.cells[i].rect = Rect(r.x, pos, r.w, r.h)
                pos += r.h + g
        else:
            gaps = [rects[j + 1].x - (rects[j].x + rects[j].w) for j in range(len(rects) - 1)] + [0.0]
            pos = rects[0].x
            for i, g in zip(order, gaps):
                r = self.cells[i].rect
                self.cells[i].rect = Rect(pos, r.y, r.w, r.h)
                pos += r.w + g
        return True

    def restack(self, index: int, front: bool) -> int:
        """Bring a cell to the front (drawn last) or send it to the back; returns its new index."""
        if not 0 <= index < len(self.cells):
            return index
        cell = self.cells.pop(index)
        if front:
            self.cells.append(cell)
            return len(self.cells) - 1
        self.cells.insert(0, cell)
        return 0

    def place_photo(self, cell_index: int, path: Path) -> None:
        """Put a photo into a cell. If it is already used elsewhere the two swap;
        otherwise the previous photo of the cell becomes unused."""
        for i, c in enumerate(self.cells):
            if c.path == path:
                self.swap_cells(i, cell_index)
                return
        old = self.cells[cell_index].path
        self.cells[cell_index].path = path
        self.excluded.discard(path)
        self.excluded.add(old)
        if old in self.locked:  # the lock belongs to the place
            self.locked.discard(old)
            self.locked.add(path)

    # ------------------------------------------------------------ files
    def missing_files(self) -> list[Path]:
        return [p for p in self.photos if not p.exists()]

    def relink(self, folder: Path) -> dict[Path, Path]:
        """Find missing photos by file name below ``folder`` and update all references."""
        missing = {p.name: p for p in self.missing_files()}
        if not missing:
            return {}
        found: dict[Path, Path] = {}
        for candidate in scan_folder(folder, recursive=True):
            old = missing.get(candidate.name)
            if old is not None and old not in found:
                found[old] = candidate
        if found:
            self._rename(found)
        return found

    def _rename(self, mapping: dict[Path, Path]) -> None:
        m = lambda p: mapping.get(p, p)  # noqa: E731
        self.photos = [m(p) for p in self.photos]
        self.excluded = {m(p) for p in self.excluded}
        self.dismissed = {m(p) for p in self.dismissed}
        self.focus = {m(p) for p in self.focus}
        self.locked = {m(p) for p in self.locked}
        self.crops = {m(p): c for p, c in self.crops.items()}
        self.captions = {m(p): t for p, t in self.captions.items()}
        self.adjusts = {m(p): a for p, a in self.adjusts.items()}
        self.trims = {m(p): t for p, t in self.trims.items()}
        for c in self.cells:
            c.path = m(c.path)

    # ------------------------------------------------------------ (de)serialisation
    def to_dict(self, base: Path | None = None) -> dict:
        def rel(p: Path) -> str:
            if base is None:
                return str(p)
            try:
                return os.path.relpath(p, base)
            except ValueError:
                return str(p)

        return {
            "version": FILE_VERSION,
            "profile": self.profile.to_dict(),
            "style": self.style.to_dict(),
            "photos": [rel(p) for p in self.photos],
            "excluded": sorted(rel(p) for p in self.excluded),
            "dismissed": sorted(rel(p) for p in self.dismissed),
            "focus": sorted(rel(p) for p in self.focus),
            "locked": sorted(rel(p) for p in self.locked),
            "cells": [{"rect": c.rect.to_list(), "photo": rel(c.path), "angle": round(c.angle, 3)} for c in self.cells],
            "crops": {rel(p): [c.zoom, c.cx, c.cy] for p, c in self.crops.items()},
            "captions": {rel(p): t for p, t in self.captions.items() if t},
            "adjusts": {rel(p): a.to_dict() for p, a in self.adjusts.items() if not a.neutral},
            "trims": {rel(p): list(t) for p, t in self.trims.items()},
            "layout": {
                "kind": self.layout_kind,
                "label": self.layout_label,
                "seed": self.seed,
                "variant": self.variant,
                "order": self.order,
                "keep_order": self.keep_order,
                "frame": self.frame,
                "shape": self.shape.to_dict() if self.shape else None,
                "shape_box": self.shape_box.to_list() if self.shape_box else None,
                "shape_spec": self.shape_spec.to_dict(),
                "max_angle": self.max_angle,
                "columns": self.columns,
                "layout_key": self.layout_key,
            },
            "watch_folder": rel(self.watch_folder) if self.watch_folder else None,
            "more_folders": [rel(f) for f in self.more_folders],
            "thresholds": {"green": self.thresholds.green, "yellow": self.thresholds.yellow},
            "export": {"quality": self.quality},
        }

    @classmethod
    def from_dict(cls, d: dict, base: Path | None = None) -> "Project":
        def ab(s: str) -> Path:
            p = Path(s)
            if not p.is_absolute() and base is not None:
                p = Path(os.path.normpath(base / p))
            return relocate(p)

        lay = d.get("layout", {})
        th = d.get("thresholds", {})
        prj = cls(
            profile=Profile.from_dict(d["profile"]),
            style=Style.from_dict(d.get("style", {})),
            photos=[ab(s) for s in d.get("photos", [])],
            excluded={ab(s) for s in d.get("excluded", [])},
            dismissed={ab(s) for s in d.get("dismissed", [])},
            focus={ab(s) for s in d.get("focus", [])},
            locked={ab(s) for s in d.get("locked", [])},
            cells=[
                ProjectCell(Rect.from_list(c["rect"]), ab(c["photo"]), float(c.get("angle", 0.0)))
                for c in d.get("cells", [])
            ],
            crops={ab(k): Crop(*v) for k, v in d.get("crops", {}).items()},
            captions={ab(k): str(v) for k, v in d.get("captions", {}).items()},
            adjusts={ab(k): Adjust.from_dict(v) for k, v in d.get("adjusts", {}).items()},
            trims={ab(k): tuple(float(x) for x in v) for k, v in d.get("trims", {}).items() if len(v) == 4},
            layout_kind=lay.get("kind", "auto"),
            layout_label=lay.get("label", ""),
            seed=int(lay.get("seed", 0)),
            variant=int(lay.get("variant", 0)),
            order=lay.get("order", "date"),
            keep_order=bool(lay.get("keep_order", False)),
            frame=lay.get("frame", "plain"),
            shape=ShapeSpec.from_dict(lay.get("shape")),
            shape_box=Rect.from_list(lay["shape_box"]) if lay.get("shape_box") else None,
            shape_spec=ShapeSpec.from_dict(lay.get("shape_spec")) or ShapeSpec(),
            max_angle=float(lay.get("max_angle", 10.0)),
            columns=int(lay.get("columns", 0)),
            layout_key=lay.get("layout_key"),
            watch_folder=ab(d["watch_folder"]) if d.get("watch_folder") else None,
            more_folders=[ab(f) for f in d.get("more_folders", [])],
            thresholds=Thresholds(float(th.get("green", 200)), float(th.get("yellow", 120))),
            quality=int(d.get("export", {}).get("quality", 95)),
        )
        return prj

    def save(self, path: Path) -> None:
        path = Path(path)
        data = self.to_dict(base=path.parent.resolve())
        tmp = path.with_name(f".{path.name}.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)

    @classmethod
    def load(cls, path: Path) -> "Project":
        path = Path(path)
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if int(data.get("version", 1)) > FILE_VERSION:
            raise ValueError("Die Projektdatei stammt aus einer neueren Version.")
        return cls.from_dict(data, base=path.parent.resolve())


def read_infos(paths: list[Path], progress=None, cancelled=None) -> tuple[dict[Path, PhotoInfo], list[Path]]:
    """Read metadata; returns infos and the paths that could not be read.

    ``progress(done, total)`` is called after every photo; when ``cancelled()``
    turns true, reading stops (the rest counts as not read)."""
    from .archive import lookup

    infos, failed = {}, []
    for i, p in enumerate(paths):
        if cancelled is not None and cancelled():
            failed.extend(paths[i:])
            break
        if progress is not None:
            progress(i, len(paths))
        try:
            st = p.stat()
            hit = lookup(p, st)  # analysed on the NAS: no need to open the file over the network
            if hit is not None and hit[1].width:
                e = hit[1]
                infos[p] = PhotoInfo(p, e.width, e.height, e.taken, st.st_mtime, st.st_size)
            else:
                infos[p] = read_info(p)
        except (OSError, ValueError, SyntaxError):
            failed.append(p)
    return infos, failed
