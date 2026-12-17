"""Copia automática del Registro en un Excel (normalmente en el Drive).

La fuente de verdad es la base de datos de PrintFlow. El Excel solo se escribe, nunca se lee:
se regenera unos segundos después de cada cambio (subida, edición, borrado, importación) y lleva
las hojas protegidas para que nadie lo edite a mano por error (se puede filtrar y ordenar).

Config (server.excel_mirror):
  - una ruta: "G:/Shared drives/LCD Projects/PrintFlow - Registro.xlsx"
  - con {drive}: "{drive}/PrintFlow - Registro.xlsx" -> la primera carpeta de projects_folders que exista
  - vacío o false: desactivado
"""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import date, datetime
from pathlib import Path

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .config import Config
from .db import DB

log = logging.getLogger("printflow.excel")

COLUMNS = [  # (cabecera como en el Excel antiguo, campo, ancho)
    ("Nº", "id", 7), ("Prioritat", "priority", 9), ("Nom", "name", 34), ("Projecte", "project", 24),
    ("Printer", "printer", 14), ("Demanat", "requested_at", 11), ("Entrega desitjada", "due_at", 11),
    ("Iniciat", "started_at", 11), ("Acabat", "finished_at", 11), ("Estat", "status", 11),
    ("Motiu fallada", "failure_reason", 20), ("Material", "material", 16), ("g", "filament_g", 8),
    ("ml", "volume_ml", 8), ("Temps (h)", "est_time_h", 9), ("Cost material (€)", "cost_material", 10),
    ("Cost total (€)", "cost_total", 10), ("Slicer", "slicer", 14), ("Capa (mm)", "layer_height_mm", 8),
    ("Observacions", "notes", 30), ("Ruta", "source_path", 40), ("Creat per", "created_by", 12),
]
DATE_FIELDS = {"requested_at", "due_at", "started_at", "finished_at"}
HEAD_FILL = PatternFill("solid", fgColor="1E3A8A")
HEAD_FONT = Font(bold=True, color="FFFFFF")


def mirror_path(cfg: Config) -> Path | None:
    raw = cfg.server.get("excel_mirror")
    if not raw:
        return None
    raw = str(raw)
    if "{drive}" in raw:
        drive = next((Path(f) for f in cfg.server.get("projects_folders") or [] if Path(f).is_dir()), None)
        if drive is None:
            return None  # el Drive no está montado en este PC
        raw = raw.replace("{drive}", str(drive))
    return cfg.resolve(raw)


def _cell(v, field: str):
    if v is None or v == "":
        return None
    if field in DATE_FIELDS and isinstance(v, str):
        try:
            return datetime.fromisoformat(v).date() if len(v) > 10 else date.fromisoformat(v)
        except ValueError:
            return v
    if isinstance(v, float):
        return round(v, 2)
    return v


def build_workbook(cfg: Config, db: DB) -> openpyxl.Workbook:
    names = {p["id"]: p.get("name", p["id"]) for p in cfg.printers}
    jobs = db.list(sort="id", desc=False, limit=10_000_000)
    groups = {"RESINA": [], "FDM": [], "Altres": []}
    for j in jobs:
        tech = (j.get("technology") or "").lower()
        groups["RESINA" if tech == "resin" else "FDM" if tech == "fdm" else "Altres"].append(j)
    if not groups["Altres"]:
        del groups["Altres"]

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for title, rows in groups.items():
        ws = wb.create_sheet(title)
        ws.append([c for c, _, _ in COLUMNS])
        for j in rows:
            j = {**j, "printer": names.get(j.get("printer_id"), j.get("printer_id")),
                 "est_time_h": j["est_time_s"] / 3600 if j.get("est_time_s") else None}
            ws.append([_cell(j.get(f), f) for _, f, _ in COLUMNS])
        _style(ws, len(rows))

    ws = wb.create_sheet("Historial")
    ws.append(["Data", "Nº", "Nom", "Qui", "Acció", "Detall"])
    for e in reversed(db.events(limit=10_000_000)):
        ws.append([e["at"].replace("T", " "), e["job_id"], e["job_name"], e["who"], e["action"],
                   ", ".join(f"{k}: {v}" for k, v in (e["detail"] or {}).items()) or None])
    _style(ws, ws.max_row - 1, widths=[17, 7, 34, 12, 12, 60])

    info = wb.create_sheet("Info")
    info.append(["Copia automàtica de PrintFlow. No l'editeu: es sobreescriu a cada canvi."])
    info.append(["Per canviar qualsevol dada, feu-ho des de PrintFlow."])
    info.append(["Actualitzat", datetime.now().strftime("%d/%m/%Y %H:%M:%S")])
    info.append(["Treballs", len(jobs)])
    info.column_dimensions["A"].width = 70
    info.protection.sheet = True
    return wb


def _style(ws, n: int, widths: list[int] | None = None) -> None:
    main = widths is None
    widths = widths or [w for _, _, w in COLUMNS]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
        c = ws.cell(row=1, column=i)
        c.fill, c.font, c.alignment = HEAD_FILL, HEAD_FONT, Alignment(vertical="center", wrap_text=True)
    if main:
        for col, (_, f, _) in enumerate(COLUMNS, 1):
            if f in DATE_FIELDS:
                for (cell,) in ws.iter_rows(min_row=2, min_col=col, max_col=col):
                    cell.number_format = "DD/MM/YYYY"
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(widths))}{n + 1}"
    # Hoja protegida sin contraseña: se puede filtrar y ordenar, pero no escribir.
    p = ws.protection
    p.sheet, p.autoFilter, p.sort, p.formatColumns = True, False, False, False


def write_mirror(cfg: Config, db: DB, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".~{path.stem}.tmp.xlsx")
    wb = build_workbook(cfg, db)
    wb.save(tmp)
    os.replace(tmp, path)  # sustitución atómica: el Drive nunca ve un archivo a medias


class ExcelMirror:
    """Regenera el Excel en segundo plano, agrupando los cambios que llegan seguidos."""

    def __init__(self, cfg: Config, db: DB, delay: float = 3.0):
        self.cfg, self.db, self.delay = cfg, db, delay
        self.path = mirror_path(cfg)
        self.last_ok: str | None = None
        self.last_error: str | None = None
        self._dirty = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def enabled(self) -> bool:
        return self.path is not None

    def start(self) -> None:
        if not self.enabled:
            return
        self.db.listeners.append(self.schedule)
        self._thread = threading.Thread(target=self._run, name="excel-mirror", daemon=True)
        self._thread.start()
        self.schedule()  # al arrancar, deja el Excel al día

    def stop(self) -> None:
        self._stop.set()
        self._dirty.set()
        if self._thread:
            self._thread.join(timeout=10)

    def schedule(self) -> None:
        self._dirty.set()

    def flush(self) -> bool:
        """Escribe ya (lo usan los tests y el botón 'Actualizar Excel')."""
        if not self.enabled:
            return False
        try:
            write_mirror(self.cfg, self.db, self.path)
            self.last_ok, self.last_error = datetime.now().isoformat(timespec="seconds"), None
            return True
        except PermissionError:
            # En Windows, si alguien lo tiene abierto en Excel, está bloqueado: se reintenta luego.
            self.last_error = "El Excel está abierto en algún PC; se actualizará al cerrarlo"
        except Exception as e:  # noqa: BLE001
            self.last_error = str(e)
        log.warning("No se ha podido actualizar %s: %s", self.path, self.last_error)
        return False

    def _run(self) -> None:
        while not self._stop.is_set():
            self._dirty.wait()
            if self._stop.is_set():
                break
            # espera a que dejen de llegar cambios (p. ej. una importación de 1.300 filas)
            while True:
                self._dirty.clear()
                if self._stop.wait(self.delay) or not self._dirty.is_set():
                    break
            if self._stop.is_set():
                break
            if not self.flush():
                self._stop.wait(30)
                self._dirty.set()

    def status(self) -> dict:
        return {"enabled": self.enabled, "path": str(self.path) if self.path else None,
                "last_ok": self.last_ok, "last_error": self.last_error}
