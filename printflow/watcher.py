"""Carpeta vigilada: lo que se deja en ella se importa solo y se mueve a importados/ o errores/."""
from __future__ import annotations

import logging
import shutil
import threading
import time
from pathlib import Path

from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from .db import MESH_TYPES
from .parsers import supported_extensions

log = logging.getLogger("printflow")
DONE, FAILED = "importados", "errores"


def _wait_stable(path: Path, checks: int = 3, interval: float = 1.0, timeout: float = 600) -> bool:
    """Espera a que el archivo deje de crecer (copias grandes desde el Drive)."""
    last, stable, start = -1, 0, time.time()
    while time.time() - start < timeout:
        try:
            size = path.stat().st_size
        except FileNotFoundError:
            return False
        stable = stable + 1 if size == last and size > 0 else 0
        if stable >= checks:
            return True
        last = size
        time.sleep(interval)
    return False


class WatchFolder(FileSystemEventHandler):
    def __init__(self, folder: Path, ingestor):
        self.folder, self.ingestor = folder, ingestor
        # Las piezas sin laminar (STL...) solo se aceptan desde la web, con todos los datos rellenos
        self.exts = tuple(e for e in supported_extensions() if e.lstrip(".") not in MESH_TYPES)
        self._seen: set[Path] = set()
        self._observer = None
        for sub in (DONE, FAILED):
            (folder / sub).mkdir(parents=True, exist_ok=True)

    def start(self):
        for p in self.folder.iterdir():   # lo que ya estaba al arrancar
            self._handle(p)
        self._observer = Observer()
        self._observer.schedule(self, str(self.folder), recursive=False)
        self._observer.daemon = True
        self._observer.start()
        log.info("Vigilando %s", self.folder)

    def stop(self):
        if self._observer:
            self._observer.stop()

    def on_created(self, event):
        if not event.is_directory:
            self._handle(Path(event.src_path))

    def on_moved(self, event):
        if not event.is_directory:
            self._handle(Path(event.dest_path))

    def _handle(self, path: Path):
        if path.is_dir() or not path.name.lower().endswith(self.exts) or path in self._seen:
            return
        self._seen.add(path)
        threading.Thread(target=self._process, args=(path,), daemon=True).start()

    def _process(self, path: Path):
        try:
            if not _wait_stable(path):
                return
            self.ingestor.ingest(path, created_by="carpeta vigilada")
            dest = self.folder / DONE
        except Exception:
            log.exception("Error importando %s", path)
            dest = self.folder / FAILED
        finally:
            self._seen.discard(path)
        try:
            target = dest / path.name
            if target.exists():
                target = dest / f"{path.stem}_{int(time.time())}{path.suffix}"
            shutil.move(str(path), target)
        except OSError:
            log.exception("No se pudo mover %s", path)
