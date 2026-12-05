"""Project state and the JSON project file (photos referenced by path, never copied)."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

from .layout import Cell, Layout, LayoutRequest, Rect, Thresholds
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
    focus: set[Path] = field(default_factory=set)  # main photos ("Hauptbild")
    cells: list[ProjectCell] = field(default_factory=list)
    crops: dict[Path, Crop] = field(default_factory=dict)
    layout_kind: str = "auto"
    layout_label: str = ""
    frame: str = "plain"  # of the applied layout
    shape: ShapeSpec | None = None  # of the applied layout
    shape_box: Rect | None = None
    shape_spec: ShapeSpec = field(default_factory=ShapeSpec)  # chosen for "Form"
    max_angle: float = 10.0
    seed: int = 0
    variant: int = 0
    order: str = "date"
    keep_order: bool = False
    watch_folder: Path | None = None
    thresholds: Thresholds = field(default_factory=Thresholds)
    quality: int = 95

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
        if not use:
            self.excluded.update(added)
        self.resort(infos, scores)
        return added

    def remove_photos(self, paths: list[Path]) -> None:
        gone = set(paths)
        self.photos = [p for p in self.photos if p not in gone]
        self.excluded -= gone
        self.focus -= gone
        for p in gone:
            self.crops.pop(p, None)
        self.cells = [c for c in self.cells if c.path not in gone]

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
    def layout_request(self, infos: dict[Path, PhotoInfo]) -> tuple[LayoutRequest, list[Path]]:
        paths = [p for p in self.active_photos() if p in infos]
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
        )
        return req, paths

    def apply_layout(self, layout: Layout, paths: list[Path]) -> None:
        self.cells = [ProjectCell(c.rect, paths[c.photo], c.angle) for c in layout.cells]
        self.layout_label = layout.label
        self.frame = layout.frame
        self.shape = layout.shape
        self.shape_box = layout.shape_box

    def render_inputs(self, infos: dict[Path, PhotoInfo]) -> tuple[Layout, list[PhotoInfo], dict[int, Crop]]:
        """Translate the project into arguments for :func:`render.render`."""
        cells = [c for c in self.cells if c.path in infos]
        photos = [infos[c.path] for c in cells]
        layout = Layout(
            "custom",
            [Cell(c.rect, i, c.angle) for i, c in enumerate(cells)],
            label=self.layout_label,
            frame=self.frame,
            shape=self.shape,
            shape_box=self.shape_box,
        )
        crops = {i: self.crops[c.path] for i, c in enumerate(cells) if c.path in self.crops}
        return layout, photos, crops

    def swap_cells(self, a: int, b: int) -> None:
        if a == b:
            return
        self.cells[a].path, self.cells[b].path = self.cells[b].path, self.cells[a].path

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
        self.focus = {m(p) for p in self.focus}
        self.crops = {m(p): c for p, c in self.crops.items()}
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
            "focus": sorted(rel(p) for p in self.focus),
            "cells": [{"rect": c.rect.to_list(), "photo": rel(c.path), "angle": round(c.angle, 3)} for c in self.cells],
            "crops": {rel(p): [c.zoom, c.cx, c.cy] for p, c in self.crops.items()},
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
            },
            "watch_folder": rel(self.watch_folder) if self.watch_folder else None,
            "thresholds": {"green": self.thresholds.green, "yellow": self.thresholds.yellow},
            "export": {"quality": self.quality},
        }

    @classmethod
    def from_dict(cls, d: dict, base: Path | None = None) -> "Project":
        def ab(s: str) -> Path:
            p = Path(s)
            if not p.is_absolute() and base is not None:
                p = Path(os.path.normpath(base / p))
            return p

        lay = d.get("layout", {})
        th = d.get("thresholds", {})
        prj = cls(
            profile=Profile.from_dict(d["profile"]),
            style=Style.from_dict(d.get("style", {})),
            photos=[ab(s) for s in d.get("photos", [])],
            excluded={ab(s) for s in d.get("excluded", [])},
            focus={ab(s) for s in d.get("focus", [])},
            cells=[
                ProjectCell(Rect.from_list(c["rect"]), ab(c["photo"]), float(c.get("angle", 0.0)))
                for c in d.get("cells", [])
            ],
            crops={ab(k): Crop(*v) for k, v in d.get("crops", {}).items()},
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
            watch_folder=ab(d["watch_folder"]) if d.get("watch_folder") else None,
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


def read_infos(paths: list[Path]) -> tuple[dict[Path, PhotoInfo], list[Path]]:
    """Read metadata; returns infos and the paths that could not be read."""
    infos, failed = {}, []
    for p in paths:
        try:
            infos[p] = read_info(p)
        except (OSError, ValueError, SyntaxError):
            failed.append(p)
    return infos, failed
