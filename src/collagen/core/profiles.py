"""Format profiles (provider presets): size, bleed, safety margin, keep-out zones."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .units import mm_to_px


@dataclass
class Zone:
    """A keep-out zone in mm, relative to the top-left corner of the final format.

    ``kind`` is ``"rect"`` or ``"ellipse"``; for an ellipse, x/y/w/h is its bounding
    box. Zones may extend beyond the format (e.g. a hole cut into the top edge).
    """

    name: str
    kind: str
    x: float
    y: float
    w: float
    h: float

    def contains(self, px: float, py: float) -> bool:
        if self.kind == "ellipse":
            rx, ry = self.w / 2, self.h / 2
            if rx <= 0 or ry <= 0:
                return False
            dx = (px - (self.x + rx)) / rx
            dy = (py - (self.y + ry)) / ry
            return dx * dx + dy * dy <= 1.0
        return self.x <= px <= self.x + self.w and self.y <= py <= self.y + self.h


@dataclass
class Profile:
    """A target format. All lengths in mm."""

    name: str
    width_mm: float
    height_mm: float
    dpi: int = 300
    bleed_mm: float = 0.0
    safety_mm: float = 0.0
    zones: list[Zone] = field(default_factory=list)
    max_file_mb: float | None = None
    builtin: bool = False

    @property
    def canvas_width_mm(self) -> float:
        return self.width_mm + 2 * self.bleed_mm

    @property
    def canvas_height_mm(self) -> float:
        return self.height_mm + 2 * self.bleed_mm

    @property
    def size_px(self) -> tuple[int, int]:
        """Exported image size in pixels, bleed included."""
        return (mm_to_px(self.canvas_width_mm, self.dpi), mm_to_px(self.canvas_height_mm, self.dpi))

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("builtin", None)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Profile":
        zones = [Zone(**z) for z in d.get("zones", [])]
        return cls(
            name=str(d["name"]),
            width_mm=float(d["width_mm"]),
            height_mm=float(d["height_mm"]),
            dpi=int(d.get("dpi", 300)),
            bleed_mm=float(d.get("bleed_mm", 0.0)),
            safety_mm=float(d.get("safety_mm", 0.0)),
            zones=zones,
            max_file_mb=d.get("max_file_mb"),
        )


def lidl_a3_portrait() -> Profile:
    """Lidl Fotos – Wandkalender A3 hoch.

    The size is the final format (no bleed included, the editor shows no bleed
    hint). Zones were estimated from a screenshot of the editor: the spiral binding
    reaches about 10 mm into the picture, the hanging cut-out is a U shape of
    roughly 41 mm width and 19 mm depth, centred at the top edge.
    """
    w, h = 305.49, 316.24
    hole_r = 20.5
    return Profile(
        name="Lidl Fotos – Wandkalender A3 hoch",
        width_mm=w,
        height_mm=h,
        dpi=300,
        bleed_mm=0.0,
        safety_mm=4.0,
        zones=[
            Zone("Spiralbindung", "rect", 0.0, 0.0, w, 10.0),
            Zone("Aufhängung", "ellipse", w / 2 - hole_r, -1.0 - hole_r, 2 * hole_r, 2 * hole_r),
        ],
        builtin=True,
    )


BUILTIN_PROFILES = [lidl_a3_portrait]


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(Path.home(), ".config")
    return Path(base) / "collagen"


def _slug(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9äöüÄÖÜß_-]+", "_", name).strip("_")
    return s or "profil"


class ProfileStore:
    """Built-in profiles plus user profiles stored as JSON files."""

    def __init__(self, directory: Path | None = None):
        self.directory = directory or (config_dir() / "profiles")

    def list(self) -> list[Profile]:
        profiles = [factory() for factory in BUILTIN_PROFILES]
        names = {p.name for p in profiles}
        if self.directory.is_dir():
            for path in sorted(self.directory.glob("*.json")):
                try:
                    p = load_profile(path)
                except (OSError, ValueError, KeyError, TypeError):
                    continue
                if p.name in names:
                    # A user copy overrides nothing built in; keep both visible.
                    p.name = f"{p.name} (eigen)"
                names.add(p.name)
                profiles.append(p)
        return profiles

    def get(self, name: str) -> Profile | None:
        for p in self.list():
            if p.name == name:
                return p
        return None

    def save(self, profile: Profile) -> Path:
        if profile.builtin:
            raise ValueError("Vorbelegte Profile können nicht überschrieben werden.")
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / f"{_slug(profile.name)}.json"
        save_profile(profile, path)
        return path

    def delete(self, name: str) -> bool:
        if not self.directory.is_dir():
            return False
        for path in self.directory.glob("*.json"):
            try:
                if load_profile(path).name == name:
                    path.unlink()
                    return True
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return False


def load_profile(path: Path) -> Profile:
    with open(path, encoding="utf-8") as f:
        return Profile.from_dict(json.load(f))


def save_profile(profile: Profile, path: Path) -> None:
    tmp = Path(str(path) + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(profile.to_dict(), f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
