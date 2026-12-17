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

VIEWABLE = {".stl": "stl", ".3mf": "3mf", ".gcode": "gcode", ".form": "form"}  # .form: imagen de PreForm
TYPE_RANK = {"stl": 0, "3mf": 0, "gcode": 1, "form": 2}  # preferencia para enseñar en 3D
MAX_DEPTH = 2          # carpeta de la ruta + 2 niveles por debajo
MAX_FILES = 3000       # el Drive puede ser lento: no recorrer carpetas enormes
CACHE_S = 600          # el listado de una carpeta se reutiliza 10 min (abrir la ficha no vuelve a recorrerla)
_cache: dict[str, tuple[float, list[Path]]] = {}
_lock = threading.Lock()
_WORD = re.compile(r"[a-z0-9]+")
_ANCHOR = "lcd projects"


def drive_root(projects_folders) -> Path | None:
    return next((Path(f) for f in projects_folders or [] if Path(f).is_dir()), None)


def _dirs(folder: Path) -> list[Path]:
    try:
        return [d for d in folder.iterdir() if d.is_dir()]
    except OSError:
        return []


def _fold(s: str) -> str:
    """Nombre de carpeta sin espacios, guiones ni mayúsculas: 'INCAPTO - F7604' == 'INCAPTO-F7604'."""
    return "".join(_WORD.findall(s.lower()))


def match_dir(parent: Path, name: str) -> Path | None:
    """La subcarpeta que corresponde a `name` aunque la hayan renombrado un poco
    ('SECRETALIGNER_E0307' -> 'SECRETALIGNER-E03', '05_POC-MVP1-1.1' -> '05_POC-MVP1.1')."""
    exact = parent / name
    if exact.is_dir():
        return exact
    dirs, want = _dirs(parent), _fold(name)
    if not want:
        return None
    for test in (lambda f: f == want,
                 lambda f: len(min(f, want, key=len)) >= 5 and (f.startswith(want) or want.startswith(f))):
        hits = [d for d in dirs if test(_fold(d.name))]
        if len(hits) == 1:
            return hits[0]
    return None


def _route_parts(route: str | None) -> list[str] | None:
    if not route:
        return None
    parts = PureWindowsPath(str(route).strip().strip('"')).parts
    idx = next((i for i, p in enumerate(parts) if p.strip().lower() == _ANCHOR), None)
    return list(parts[idx + 1:]) if idx is not None else None


def resolve_route(route: str | None, projects_folders) -> Path | None:
    """'G:\\Unitats compartides\\LCD Projects\\KEYA - I67\\PRINT' -> <LCD Projects de este PC>/KEYA - I67/PRINT.
    Sigue la ruta carpeta a carpeta, tolerando renombrados; se para en la última que encuentra, pero
    nunca en la raíz del proyecto (recorrerla entera es lento y casi nunca acierta)."""
    parts, root = _route_parts(route), drive_root(projects_folders)
    if not parts or root is None:
        return None
    path = root
    for i, part in enumerate(parts):
        nxt = match_dir(path, part)
        if nxt is None:
            if i == len(parts) - 1 and (path / part).is_file():
                return path / part
            break
        path = nxt
    return path if len(path.relative_to(root).parts) >= 2 else None


_COPIES = re.compile(r"(\s*[x×]\s*\d+|\s*\(\d+\)|\s+copia)\s*$", re.I)


def _norm(s: str) -> str:
    """Nombre comparable: sin extensión, sin ' x3' / '(2)' / ' copia' al final, solo letras y números."""
    s = s.lower().strip()
    for ext in (".form", ".stl", ".3mf", ".gcode", ".obj", ".step", ".stp"):
        s = s.removesuffix(ext)
    s = _COPIES.sub("", s)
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


def candidates(folder: Path, name: str, root: Path | None = None) -> list[dict]:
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
                    "size": size, "score": score(name, f.stem), "key": _key(f, root)})
    out.sort(key=lambda c: (-c["score"], TYPE_RANK[c["type"]], c["rel"].count("/"), c["name"].lower()))
    return out


def best_guess(cands: list[dict], min_score: int = 1) -> dict | None:
    """La más parecida aunque no sea segura (se enseña marcada como "posible")."""
    good = [c for c in cands if c["score"] >= min_score]
    return good[0] if good else None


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


def _key(f: Path, root: Path | None) -> str:
    try:
        return f.relative_to(root).as_posix() if root else str(f)
    except ValueError:
        return str(f)


def best_match(cands: list[dict], near: str | None = None) -> dict | None:
    """Solo se vincula sola si es seguro: un único archivo con el mismo nombre que el trabajo
    (el mismo nombre en varios formatos o copias idénticas en varias carpetas cuentan como uno)."""
    top = [c for c in cands if c["score"] == 100]
    if not top:
        return None
    meshes = [c for c in top if c["type"] in ("stl", "3mf")] or [c for c in top if c["type"] == "gcode"] or top
    by_type = {}
    for c in meshes:
        by_type.setdefault(c["type"], set()).add(c["size"])
    if all(len(sizes) == 1 for sizes in by_type.values()):
        return sorted(meshes, key=lambda c: (TYPE_RANK[c["type"]], c["rel"].count("/"), c["rel"]))[0]
    if near:  # varias versiones con el mismo nombre: vale la que está claramente más cerca de la ruta del Excel
        want = near.split("/")

        def closeness(c):
            n = 0
            for a, b in zip(c["key"].split("/"), want):
                if _fold(a) != _fold(b):
                    break
                n += 1
            return n
        ranked = sorted(meshes, key=closeness, reverse=True)
        if len(ranked) == 1 or closeness(ranked[0]) > closeness(ranked[1]):
            return ranked[0]
    return None  # mismo nombre pero archivos distintos y ninguno más cerca: que elija una persona


# ---- Búsqueda por nombre en todo el proyecto (cuando la ruta del Excel ya no vale) ----

def project_dir(route: str | None, project: str | None, root: Path | None) -> Path | None:
    """Carpeta del proyecto en el Drive: la de la ruta, o la que se llama como el proyecto."""
    if root is None:
        return None
    parts = _route_parts(route)
    if parts and (d := match_dir(root, parts[0])):
        return d
    if not project:
        return None
    try:
        dirs = [d for d in root.iterdir() if d.is_dir()]
    except OSError:
        return None
    want = _norm(project)
    for test in (lambda d: d.name.lower() == project.lower(),
                 lambda d: _norm(d.name) == want,
                 lambda d: _norm(d.name.split(" - ")[0].split("_")[0]) == want):
        hits = [d for d in dirs if test(d)]
        if len(hits) == 1:
            return hits[0]
    return None


class ProjectIndex:
    """Lista de piezas (stl/3mf/gcode) de cada proyecto del Drive, hecha en segundo plano.

    Recorrer un proyecto entero del Drive puede tardar minutos, así que la primera vez se lanza
    en un hilo y se guarda en disco; mientras tanto la ficha dice "buscando". Se rehace cada 12 h."""

    MAX_AGE = 12 * 3600

    def __init__(self, cache_dir: Path):
        self.cache_dir = cache_dir
        self._mem: dict[str, tuple[float, list[dict]]] = {}
        self._building: set[str] = set()
        self._lock = threading.Lock()

    def _file(self, folder: Path) -> Path:
        import hashlib
        return self.cache_dir / (hashlib.sha1(str(folder).encode()).hexdigest()[:16] + ".json")

    def get(self, folder: Path, wait: float = 0) -> list[dict] | None:
        """Archivos del proyecto, o None si aún se está buscando."""
        import json
        key = str(folder)
        with self._lock:
            hit = self._mem.get(key)
        if hit is None and self._file(folder).exists():
            try:
                d = json.loads(self._file(folder).read_text(encoding="utf-8"))
                hit = (d["at"], d["files"])
                with self._lock:
                    self._mem[key] = hit
            except (OSError, ValueError, KeyError):
                hit = None
        if hit is None or time.time() - hit[0] > self.MAX_AGE:
            self._start(folder)
            if wait:
                t0 = time.monotonic()
                while key in self._building and time.monotonic() - t0 < wait:
                    time.sleep(0.05)
                with self._lock:
                    hit = self._mem.get(key) or hit
        return hit[1] if hit else None

    def building(self, folder: Path) -> bool:
        return str(folder) in self._building

    def _start(self, folder: Path) -> None:
        with self._lock:
            if str(folder) in self._building:
                return
            self._building.add(str(folder))
        threading.Thread(target=self._build, args=(folder,), daemon=True, name="drive-index").start()

    def _build(self, folder: Path) -> None:
        import json
        import os
        files = []
        try:
            stack = [folder]
            while stack:
                d = stack.pop()
                try:
                    with os.scandir(d) as it:
                        for e in it:
                            try:
                                if e.is_dir(follow_symlinks=False):
                                    stack.append(Path(e.path))
                                elif os.path.splitext(e.name)[1].lower() in VIEWABLE:
                                    files.append({"rel": Path(e.path).relative_to(folder).as_posix(),
                                                  "size": e.stat().st_size})
                            except OSError:
                                continue
                except OSError:
                    continue
            now = time.time()
            with self._lock:
                self._mem[str(folder)] = (now, files)
            try:
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                self._file(folder).write_text(json.dumps({"folder": str(folder), "at": now, "files": files}),
                                              encoding="utf-8")
            except OSError:
                pass
        finally:
            with self._lock:
                self._building.discard(str(folder))


def name_matches(folder: Path, files: list[dict], name: str, root: Path | None, min_score: int = 70) -> list[dict]:
    out = []
    for f in files:
        rel = f["rel"]
        stem = rel.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        sc = score(name, stem)
        if sc >= min_score:
            out.append({"rel": rel, "name": rel.rsplit("/", 1)[-1], "type": VIEWABLE[Path(rel).suffix.lower()],
                        "size": f["size"], "score": sc, "key": _key(folder / rel, root)})
    out.sort(key=lambda c: (-c["score"], TYPE_RANK[c["type"]], c["rel"].count("/"), c["rel"].lower()))
    return out
