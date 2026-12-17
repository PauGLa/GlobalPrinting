"""Web local de PrintFlow (FastAPI). Arranque: python -m printflow"""
from __future__ import annotations

import csv
import io
import logging
import shutil
import tempfile
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import Config, load_config
from .db import DB, PRIORITIES, STATUSES
from .ingest import Ingestor
from .parsers import supported_extensions

log = logging.getLogger("printflow")
STATIC = Path(__file__).parent / "static"


class JobPatch(BaseModel):
    project: str | None = None
    priority: str | None = None
    tags: str | None = None
    status: str | None = None
    failure_reason: str | None = None
    material: str | None = None
    printer_id: str | None = None
    labor_h: float | None = None
    due_at: str | None = None
    notes: str | None = None
    filament_g: float | None = None
    volume_ml: float | None = None
    est_time_s: float | None = None


def create_app(cfg: Config | None = None, *, start_watcher: bool = True) -> FastAPI:
    cfg = cfg or load_config()
    db = DB(cfg.data_dir / "printflow.db")
    formlabs = None
    if cfg.formlabs.get("enabled"):
        from .integrations.formlabs import FormlabsClient
        formlabs = FormlabsClient(cfg.formlabs["local_api"])
    ingestor = Ingestor(cfg, db, formlabs)
    watcher = None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        nonlocal watcher
        folder = cfg.resolve(cfg.server.get("watch_folder"))
        if start_watcher and folder:
            from .watcher import WatchFolder
            folder.mkdir(parents=True, exist_ok=True)
            watcher = WatchFolder(folder, ingestor)
            watcher.start()
        yield
        if watcher:
            watcher.stop()

    app = FastAPI(title="PrintFlow", lifespan=lifespan)
    app.state.cfg, app.state.db, app.state.ingestor = cfg, db, ingestor

    @app.get("/api/meta")
    def meta():
        return {
            "printers": [{k: p.get(k) for k in ("id", "name", "technology", "connector")} for p in cfg.printers],
            "materials": cfg.materials, "statuses": STATUSES, "priorities": PRIORITIES,
            "projects": db.distinct("project"), "extensions": supported_extensions(),
        }

    @app.post("/api/jobs")
    async def upload(files: list[UploadFile] = File(...), project: str = Form(""), priority: str = Form("Mitja"),
                     tags: str = Form(""), due_at: str = Form(""), created_by: str = Form(""),
                     source_path: str = Form(""), allow_duplicate: bool = Form(False)):
        results = []
        for up in files:
            name = Path(up.filename or "archivo").name
            if not name.lower().endswith(tuple(supported_extensions())):
                results.append({"file_name": name, "error": "Formato no soportado"})
                continue
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp) / name
                with tmp_path.open("wb") as f:
                    shutil.copyfileobj(up.file, f)
                try:
                    r = ingestor.ingest(tmp_path, original_name=name, project=project or None,
                                        priority=priority, tags=tags, due_at=due_at or None,
                                        created_by=created_by or None, source_path=source_path or None,
                                        allow_duplicate=allow_duplicate)
                    results.append({"file_name": name, **r})
                except Exception as e:
                    log.exception("Error importando %s", name)
                    results.append({"file_name": name, "error": str(e)})
        return {"results": results}

    @app.get("/api/jobs")
    def list_jobs(status: str = "", printer_id: str = "", material: str = "", project: str = "",
                  technology: str = "", priority: str = "", q: str = "", tag: str = "",
                  sort: str = "id", desc: bool = True, limit: int = 500, offset: int = 0):
        filters = dict(status=status, printer_id=printer_id, material=material, project=project,
                       technology=technology, priority=priority)
        return db.list(filters, q=q or None, tag=tag or None, sort=sort, desc=desc, limit=limit, offset=offset)

    def _job(job_id: int) -> dict:
        j = db.get(job_id)
        if not j:
            raise HTTPException(404, "Trabajo no encontrado")
        return j

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: int):
        return _job(job_id)

    @app.patch("/api/jobs/{job_id}")
    def patch_job(job_id: int, patch: JobPatch):
        j = _job(job_id)
        fields = patch.model_dump(exclude_unset=True)
        if "status" in fields and fields["status"] not in STATUSES:
            raise HTTPException(400, f"Estado no válido: {fields['status']}")
        if "priority" in fields and fields["priority"] not in PRIORITIES:
            raise HTTPException(400, f"Prioridad no válida: {fields['priority']}")
        if "printer_id" in fields and fields["printer_id"] and not cfg.printer(fields["printer_id"]):
            raise HTTPException(400, "Impresora desconocida")
        if "material" in fields and fields["material"] and not cfg.material(fields["material"]):
            raise HTTPException(400, "Material desconocido")
        now = datetime.now().isoformat(timespec="seconds")
        if fields.get("status") == "imprimiendo" and not j.get("started_at"):
            fields["started_at"] = now
        if fields.get("status") in ("hecho", "fallido"):
            fields["finished_at"] = now
        db.update(job_id, fields)
        return ingestor.recompute(job_id)

    @app.delete("/api/jobs/{job_id}")
    def delete_job(job_id: int):
        _job(job_id)
        db.delete(job_id)
        return {"ok": True}

    @app.get("/api/jobs/{job_id}/thumbnail")
    def thumbnail(job_id: int):
        j = _job(job_id)
        if not j.get("thumbnail"):
            raise HTTPException(404, "Sin miniatura")
        return FileResponse(ingestor.thumbs_dir / j["thumbnail"], media_type="image/png")

    @app.get("/api/jobs/{job_id}/file")
    def download(job_id: int):
        j = _job(job_id)
        p = Path(j["stored_path"] or "")
        if not p.exists():
            raise HTTPException(404, "Archivo no encontrado")
        return FileResponse(p, filename=j["file_name"])

    @app.get("/api/export.csv")
    def export_csv(status: str = "", printer_id: str = "", material: str = "", project: str = "",
                   technology: str = "", priority: str = "", q: str = "", tag: str = ""):
        rows = list_jobs(status, printer_id, material, project, technology, priority, q, tag,
                         sort="id", desc=False, limit=100000)
        cols = [("Nº", "id"), ("Prioritat", "priority"), ("Nom", "name"), ("Projecte", "project"),
                ("Printer", "printer_id"), ("Demanat", "requested_at"), ("Entrega desitjada", "due_at"),
                ("Iniciat", "started_at"), ("Acabat", "finished_at"), ("Estat", "status"),
                ("Motiu fallada", "failure_reason"), ("Ruta", "source_path"), ("Material", "material"),
                ("g", "filament_g"), ("ml", "volume_ml"), ("Temps (h)", "est_time_s"),
                ("Cost material (€)", "cost_material"), ("Cost total (€)", "cost_total"),
                ("Slicer", "slicer"), ("Capa (mm)", "layer_height_mm"), ("Etiquetes", "tags")]
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        w.writerow([c for c, _ in cols])
        for r in rows:
            vals = []
            for _, k in cols:
                v = r.get(k)
                if k == "est_time_s" and v is not None:
                    v = round(v / 3600, 2)
                if isinstance(v, float):
                    v = f"{v:.2f}".replace(".", ",")
                vals.append("" if v is None else v)
            w.writerow(vals)
        data = "\ufeff" + buf.getvalue()  # BOM para que Excel abra bien los acentos
        return StreamingResponse(iter([data]), media_type="text/csv",
                                 headers={"Content-Disposition": "attachment; filename=printflow.csv"})

    app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
    return app
