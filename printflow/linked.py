"""Encuentra en el Drive el archivo de la pieza de una fila del Excel antiguo.

La columna "Ruta" del Excel apunta a una carpeta del Drive con la letra y el idioma de quien la
escribió (G:\\Unitats compartides\\LCD Projects\\..., H:\\Unidades compartidas\\...). Aquí se traduce a la
carpeta "LCD Projects" que existe en este PC (projects_folders) y se buscan dentro los archivos que el
visor sabe mostrar, ordenados por parecido con el nombre del trabajo.
"""
from __future__ import annotations

import re
import threading
import time
from pathlib import Path, PureWindowsPath

VIEWABLE = {".stl": "stl", ".3mf": "3mf", ".gcode": "gcode"}
MAX_DEPTH = 2          # carpeta de la ruta + 2 niveles por debajo
MAX_FILES = 3000       # el Drive puede ser lento: no recorrer carpetas enormes
CACHE_S = 600          # el listado de una carpeta se reutiliza 10 min (abrir la ficha no vuelve a recorrerla)
_cache: dict[str, tuple[float, list[Path]]] = {}
_lock = threading.Lock()
_WORD = re.compile(r"[a-z0-9]+")
_ANCHOR = "lcd projects"


def drive_root(projects_folders) -> Path | None:
    return next((Path(f) for f in projects_folders or [] if Path(f).is_dir()), None)


def resolve_route(route: str | None, projects_folders) -> Path | None:
    """'G:\\Unitats compartides\\LCD Projects\\KEYA - I67\\PRINT' -> <LCD Projects de este PC>/KEYA - I67/PRINT."""
    if not route:
        return None
    parts = PureWindowsPath(str(route).strip().strip('"')).parts
    idx = next((i for i, p in enumerate(parts) if p.strip().lower() == _ANCHOR), None)
    root = drive_root(projects_folders)
    if idx is None or root is None:
        return None
    path = root.joinpath(*parts[idx + 1:])
    # Si la ruta exacta ya no existe (carpeta renombrada), se sube hasta la primera que exista, pero sin
    # llegar a la raíz del proyecto: recorrerla entera es lento y casi nunca acierta.
    while not path.exists() and len(path.relative_to(root).parts) > 2:
        path = path.parent
    return path if path.exists() and len(path.relative_to(root).parts) >= 2 else None


def _norm(s: str) -> str:
    s = s.lower()
    for ext in (".form", ".stl", ".3mf", ".gcode", ".obj", ".step", ".stp"):
        s = s.removesuffix(ext)
    return "".join(_WORD.findall(s))


def score(name: str, file_stem: str) -> int:
    a, b = _norm(name), _norm(file_stem)
    if not a or not b:
        return 0
    if a == b:
        return 100
    if a in b or b in a:
        return 70
    wa, wb = set(_WORD.findall(name.lower())), set(_WORD.findall(file_stem.lower()))
    common = len(wa & wb)
    return int(50 * common / max(len(wa), 1)) if common else 0


def candidates(folder: Path, name: str) -> list[dict]:
    if folder.is_file():
        files = [folder] if folder.suffix.lower() in VIEWABLE else []
        base = folder.parent
    else:
        files, base = _scan(folder), folder
    out = []
    for f in files:
        try:
            size = f.stat().st_size
        except OSError:
            continue
        out.append({"rel": f.relative_to(base).as_posix(), "name": f.name, "type": VIEWABLE[f.suffix.lower()],
                    "size": size, "score": score(name, f.stem)})
    out.sort(key=lambda c: (-c["score"], c["type"] == "gcode", c["rel"].count("/"), c["name"].lower()))
    return out


def _scan(folder: Path) -> list[Path]:
    key = str(folder)
    with _lock:
        hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < CACHE_S:
        return hit[1]
    files: list[Path] = []
    stack = [(folder, 0)]
    while stack and len(files) < MAX_FILES:
        d, depth = stack.pop()
        try:
            entries = list(d.iterdir())
        except OSError:
            continue
        for e in entries:
            if e.is_dir():
                if depth < MAX_DEPTH:
                    stack.append((e, depth + 1))
            elif e.suffix.lower() in VIEWABLE:
                files.append(e)
    with _lock:
        if len(_cache) > 500:
            _cache.clear()
        _cache[key] = (time.monotonic(), files)
    return files


def best_match(cands: list[dict]) -> dict | None:
    """Solo se vincula sola si hay un único archivo con el mismo nombre que el trabajo."""
    top = [c for c in cands if c["score"] == 100]
    types = {c["type"] for c in top}
    if len(top) == 1 or (top and len(types) == len(top)):
        # mismo nombre en varios formatos: se prefiere la malla (stl/3mf) al gcode
        return top[0]
    return None
