"""Find files again when a network share is mounted under a different name.

GVFS (Nautilus, Dolphin via kio-gvfs, ...) mounts a share below
``/run/user/<uid>/gvfs/`` in a folder named after the URL it was opened with,
e.g. ``smb-share:server=192.168.178.147,share=fotos``. Opening the same NAS
as ``smb://nas.local/fotos`` gives ``smb-share:server=nas.local,share=fotos``,
so paths saved in a project no longer exist although the photos are there.
``relocate`` maps such paths to a currently mounted share with the same name.
"""

from __future__ import annotations

import os
from pathlib import Path

_cache: dict[tuple[str, str], Path | None] = {}  # (old mount dir, first rest part) -> new mount dir


def _gvfs_dirs() -> list[Path]:
    dirs = []
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        dirs.append(Path(runtime) / "gvfs")
    if hasattr(os, "getuid"):
        dirs.append(Path(f"/run/user/{os.getuid()}/gvfs"))
    dirs.append(Path.home() / ".gvfs")
    seen, out = set(), []
    for d in dirs:
        if d not in seen:
            seen.add(d)
            out.append(d)
    return out


def _parse(name: str) -> tuple[str, dict[str, str]] | None:
    """``smb-share:server=x,share=y`` -> ("smb-share", {"server": "x", "share": "y"})."""
    kind, sep, rest = name.partition(":")
    if not sep:
        return None
    keys = {}
    for part in rest.split(","):
        k, eq, v = part.partition("=")
        if eq:
            keys[k.lower()] = v.lower()
    return kind, keys


def _split(path: Path) -> tuple[Path, list[str]] | None:
    """Split a GVFS path into its mount folder and the parts below it."""
    parts = path.parts
    for i in range(len(parts) - 1):
        if parts[i] in ("gvfs", ".gvfs") and _parse(parts[i + 1]) is not None:
            return Path(*parts[: i + 2]), list(parts[i + 2:])
    return None


def _candidates(old: Path) -> list[Path]:
    parsed = _parse(old.name)
    if parsed is None:
        return []
    kind, keys = parsed
    ident = {k: v for k, v in keys.items() if k not in ("server", "host", "domain", "user", "port")}
    if not ident:  # nothing but the server: can't tell shares apart
        return []
    found = []
    for d in _gvfs_dirs():
        try:
            entries = list(d.iterdir())
        except OSError:
            continue
        for m in entries:
            if m == old:
                continue
            p = _parse(m.name)
            if p is None or p[0] != kind:
                continue
            if all(p[1].get(k) == v for k, v in ident.items()):
                found.append(m)
    # same user first
    found.sort(key=lambda m: (_parse(m.name)[1].get("user") != keys.get("user")))
    return found


def relocate(path: Path) -> Path:
    """``path`` itself, or the same file on a share that is now mounted under another name."""
    split = _split(path)
    if split is None:
        return path
    old, rest = split
    if old.exists():  # mount is up under the saved name
        return path
    key = (str(old), rest[0] if rest else "")
    if key not in _cache:
        new = None
        for m in _candidates(old):
            if m.joinpath(*rest[:1]).exists():
                new = m
                break
        _cache[key] = new
    new = _cache[key]
    return new.joinpath(*rest) if new is not None else path


def clear_cache() -> None:
    _cache.clear()
