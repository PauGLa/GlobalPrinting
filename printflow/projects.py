"""Proyectos: subcarpetas de la carpeta del Drive (Google Drive para escritorio) más los ya usados."""
from __future__ import annotations

import time
from pathlib import Path

_CACHE: dict = {"t": 0.0, "items": [], "folder": None}
TTL = 60


def drive_projects(folders: list[str]) -> tuple[list[str], str | None]:
    if time.time() - _CACHE["t"] < TTL:
        return _CACHE["items"], _CACHE["folder"]
    items, used = [], None
    for f in folders or []:
        p = Path(f)
        try:
            if p.is_dir():
                items = sorted((c.name for c in p.iterdir() if c.is_dir() and not c.name.startswith((".", "~"))),
                               key=str.lower)
                used = str(p)
                break
        except OSError:
            continue
    _CACHE.update(t=time.time(), items=items, folder=used)
    return items, used
