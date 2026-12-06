"""Style templates: the whole "Gestaltung" (gaps, frame, shadow, deco,
background, filter) under a name, to reuse it for other collages or calendars."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from .adjust import Adjust
from .profiles import _slug, config_dir
from .render import Background, Style


def builtin_styles() -> list[tuple[str, Style]]:
    return [
        ("Klassisch weiß", Style(gap_mm=3.0, background=Background(color="#ffffff"))),
        ("Galerie mit Rahmen", Style(gap_mm=6.0, margin_mm=10.0, border_mm=2.0, border_color="#ffffff", shadow=True,
                                     background=Background(color="#ecebe7"))),
        ("Pinnwand", Style(gap_mm=6.0, shadow=True, deco="pin", background=Background(color="#c9a77c"))),
        ("Vintage-Album", Style(gap_mm=5.0, margin_mm=8.0, shadow=True, deco="tape",
                                background=Background(color="#efe6d2"), adjust=Adjust(filter="vintage", amount=80))),
        ("Schwarz-Weiß elegant", Style(gap_mm=4.0, margin_mm=8.0, border_mm=1.5, border_color="#ffffff",
                                       background=Background(color="#1d1d1f"), adjust=Adjust(filter="bw"))),
        ("Sommer", Style(gap_mm=4.0, radius_mm=3.0, background=Background("gradient", "#fff4d6", "#ffd9a8", 90.0),
                         adjust=Adjust(filter="warm", amount=60))),
        ("Winter", Style(gap_mm=4.0, radius_mm=3.0, background=Background("gradient", "#f4f8fc", "#d6e4f2", 90.0),
                         adjust=Adjust(filter="cool", amount=60))),
    ]


class StyleStore:
    """Built-in templates plus the user's own (JSON files)."""

    def __init__(self, directory: Path | None = None):
        self.directory = directory or (config_dir() / "stile")

    def list(self) -> list[tuple[str, Style, bool]]:
        """(name, style, builtin) – own templates after the built-in ones."""
        out = [(n, s, True) for n, s in builtin_styles()]
        names = {n for n, _s, _b in out}
        if self.directory.is_dir():
            for path in sorted(self.directory.glob("*.json")):
                try:
                    d = json.loads(path.read_text(encoding="utf-8"))
                    name = str(d["name"])
                    style = Style.from_dict(d["style"])
                except (OSError, ValueError, KeyError, TypeError):
                    continue
                if name not in names:
                    out.append((name, style, False))
                    names.add(name)
        return out

    def get(self, name: str) -> Style | None:
        for n, s, _b in self.list():
            if n == name:
                return s
        return None

    def save(self, name: str, style: Style) -> Path:
        if name in {n for n, _s in builtin_styles()}:
            raise ValueError(f"„{name}“ ist eine mitgelieferte Vorlage – bitte einen anderen Namen wählen.")
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / f"{_slug(name)}.json"
        path.write_text(json.dumps({"name": name, "style": template_of(style).to_dict()}, ensure_ascii=False, indent=2),
                        encoding="utf-8")
        return path

    def delete(self, name: str) -> bool:
        if not self.directory.is_dir():
            return False
        for path in self.directory.glob("*.json"):
            try:
                if json.loads(path.read_text(encoding="utf-8")).get("name") == name:
                    path.unlink()
                    return True
            except (OSError, ValueError):
                continue
        return False


def template_of(style: Style) -> Style:
    """What a template stores: everything but per-collage details (the photo
    chosen for a blurred background)."""
    return replace(style, background=replace(style.background, blur_photo=0))


def apply_template(current: Style, template: Style) -> Style:
    """The template's look; the smart-crop setting stays as the user set it."""
    return replace(template, smart_crop=current.smart_crop, background=replace(template.background))
