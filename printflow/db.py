from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

STATUSES = ("pendiente", "laminando", "en_cola", "imprimiendo", "hecho", "fallido")
PRIORITIES = ("Alta", "Mitja", "Baixa")

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    created_by TEXT,
    name TEXT NOT NULL,
    file_name TEXT NOT NULL,
    file_type TEXT,
    file_hash TEXT NOT NULL,
    stored_path TEXT,
    source_path TEXT,
    project TEXT,
    priority TEXT DEFAULT 'Mitja',
    tags TEXT DEFAULT '',
    status TEXT DEFAULT 'pendiente',
    failure_reason TEXT,
    technology TEXT,
    slicer TEXT,
    slicer_version TEXT,
    printer_model TEXT,
    printer_id TEXT,
    material TEXT,
    material_type TEXT,
    material_profile TEXT,
    material_color TEXT,
    print_profile TEXT,
    layer_height_mm REAL,
    nozzle_mm REAL,
    layers INTEGER,
    est_time_s REAL,
    filament_mm REAL,
    filament_g REAL,
    volume_ml REAL,
    sliced INTEGER DEFAULT 0,
    labor_h REAL DEFAULT 0,
    cost_material REAL,
    cost_total REAL,
    cost_detail TEXT,
    requested_at TEXT,
    due_at TEXT,
    started_at TEXT,
    finished_at TEXT,
    thumbnail TEXT,
    warnings TEXT,
    notes TEXT,
    quality TEXT,
    supports TEXT
);
CREATE TABLE IF NOT EXISTS job_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL,
    job_name TEXT,
    at TEXT NOT NULL,
    who TEXT,
    action TEXT NOT NULL,
    detail TEXT
);
CREATE INDEX IF NOT EXISTS ix_events_job ON job_events(job_id);
CREATE INDEX IF NOT EXISTS ix_jobs_hash ON jobs(file_hash);
CREATE INDEX IF NOT EXISTS ix_jobs_status ON jobs(status);
"""

MIGRATIONS = [("quality", "TEXT"), ("supports", "TEXT"), ("placement", "TEXT"),
              ("material_price", "REAL"),  # €/kg o €/l fijado (p. ej. el que aplicó el Excel antiguo)
              ("linked_path", "TEXT"),
              ("link_certain", "INTEGER"),
              ("link_note", "TEXT"),        # cómo se encontró la pieza (se enseña en el visor)  # 1 = pieza segura/confirmada, 0 = la más parecida (por confirmar)
              ("prepared_path", "TEXT"),    # .form/.gcode laminado por el slicer real, listo para enviar
              ("prepare_state", "TEXT")]    # JSON: estado del laminado (paso, error, informe)     # archivo de la pieza en el Drive (filas del Excel)
QUALITIES = ("rigida", "estandar", "rapida", "flexible")
SUPPORTS = ("ninguno", "normales", "arbol")
MESH_TYPES = ("stl", "obj", "step", "stp")

FILTERABLE = {"status", "printer_id", "material", "project", "technology", "priority", "slicer", "file_type"}
SORTABLE = {"id", "created_at", "name", "project", "printer_id", "material", "est_time_s",
            "filament_g", "volume_ml", "cost_total", "status", "priority", "due_at"}


class DB:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self.listeners: list = []  # se llaman tras cada cambio en jobs (p. ej. la copia en Excel)
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.execute("PRAGMA journal_mode=WAL")
            have = {r[1] for r in self._conn.execute("PRAGMA table_info(jobs)")}
            for col, typ in MIGRATIONS:
                if col not in have:
                    self._conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} {typ}")

    def insert(self, row: dict) -> int:
        row = {**row, "created_at": row.get("created_at") or datetime.now().isoformat(timespec="seconds")}
        cols = ", ".join(row)
        qs = ", ".join("?" for _ in row)
        with self._lock, self._conn:
            cur = self._conn.execute(f"INSERT INTO jobs ({cols}) VALUES ({qs})", list(row.values()))
        self._changed()
        return cur.lastrowid

    def update(self, job_id: int, fields: dict) -> None:
        if not fields:
            return
        sets = ", ".join(f"{k} = ?" for k in fields)
        with self._lock, self._conn:
            self._conn.execute(f"UPDATE jobs SET {sets} WHERE id = ?", [*fields.values(), job_id])
        self._changed()

    def log(self, job_id: int, action: str, who: str | None = None, detail: dict | None = None,
            job_name: str | None = None) -> None:
        if job_name is None:
            r = self._conn.execute("SELECT name FROM jobs WHERE id = ?", (job_id,)).fetchone()
            job_name = r[0] if r else None
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO job_events (job_id, job_name, at, who, action, detail) VALUES (?, ?, ?, ?, ?, ?)",
                (job_id, job_name, datetime.now().isoformat(timespec="seconds"), who, action,
                 json.dumps(detail, ensure_ascii=False) if detail else None))

    def events(self, job_id: int | None = None, limit: int = 200) -> list[dict]:
        sql, args = "SELECT * FROM job_events", []
        if job_id is not None:
            sql += " WHERE job_id = ?"
            args.append(job_id)
        sql += " ORDER BY id DESC LIMIT ?"
        out = []
        for r in self._conn.execute(sql, [*args, limit]):
            d = dict(r)
            d["detail"] = json.loads(d["detail"]) if d["detail"] else None
            out.append(d)
        return out

    def get(self, job_id: int) -> dict | None:
        r = self._conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return _row(r) if r else None

    def find_by_hash(self, file_hash: str) -> list[dict]:
        return [_row(r) for r in self._conn.execute(
            "SELECT * FROM jobs WHERE file_hash = ? ORDER BY id", (file_hash,))]

    def delete(self, job_id: int) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
        self._changed()

    def _changed(self) -> None:
        for fn in self.listeners:
            try:
                fn()
            except Exception:  # un listener roto nunca debe tumbar una escritura
                pass

    def list(self, filters: dict | None = None, q: str | None = None, tag: str | None = None,
             sort: str = "id", desc: bool = True, limit: int = 500, offset: int = 0) -> list[dict]:
        where, args = [], []
        for k, v in (filters or {}).items():
            if k in FILTERABLE and v not in (None, ""):
                where.append(f"{k} = ?")
                args.append(v)
        if q:
            where.append("(name LIKE ? OR project LIKE ? OR tags LIKE ? OR notes LIKE ?)")
            args += [f"%{q}%"] * 4
        if tag:
            where.append("(',' || tags || ',') LIKE ?")
            args.append(f"%,{tag},%")
        sql = "SELECT * FROM jobs"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sort = sort if sort in SORTABLE else "id"
        sql += f" ORDER BY {sort} {'DESC' if desc else 'ASC'} LIMIT ? OFFSET ?"
        return [_row(r) for r in self._conn.execute(sql, [*args, limit, offset])]

    def distinct(self, col: str) -> list[str]:
        if col not in FILTERABLE:
            return []
        return [r[0] for r in self._conn.execute(
            f"SELECT DISTINCT {col} FROM jobs WHERE {col} IS NOT NULL AND {col} != '' ORDER BY 1")]


def _row(r: sqlite3.Row) -> dict:
    d = dict(r)
    for k in ("warnings", "cost_detail", "placement", "prepare_state"):
        if d.get(k):
            try:
                d[k] = json.loads(d[k])
            except ValueError:
                pass
    d["sliced"] = bool(d.get("sliced"))
    return d
