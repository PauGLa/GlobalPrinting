"""Web local de PrintFlow (FastAPI). Arranque: python -m printflow"""
from __future__ import annotations

import base64
import hashlib
import csv
import io
import json
import logging
import re
import shutil
import threading
import uuid
from urllib.parse import unquote
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi import Header, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import Config, load_config
from .live import LiveStatus
from .db import DB, MESH_TYPES, PRIORITIES, QUALITIES, STATUSES, SUPPORTS
from .excel_mirror import ExcelMirror
from .ingest import Ingestor
from .linked import (VIEWABLE, ProjectIndex, best_guess, best_match, candidates, drive_root, name_matches, project_dir,
                     resolve_route)
from .linked import _norm as _norm_name
from .parsers import supported_extensions
from .preview import cached_toolpath, threemf_to_stl
from .projects import drive_projects
from . import settings

log = logging.getLogger("printflow")
STATIC = Path(__file__).parent / "static"


INSTALLER_PS1 = r"""
$ErrorActionPreference = 'Stop'
$dir = Join-Path $env:LOCALAPPDATA 'PrintFlow'
New-Item -ItemType Directory -Force -Path $dir | Out-Null
$ico = Join-Path $dir 'printflow.ico'
Invoke-WebRequest -UseBasicParsing '{URL}/icon.ico' -OutFile $ico
$edge = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe' -ErrorAction SilentlyContinue).'(default)'
if (-not $edge) { $edge = Join-Path ${env:ProgramFiles(x86)} 'Microsoft\Edge\Application\msedge.exe' }
$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) 'PrintFlow.lnk'))
$lnk.TargetPath = $edge
$lnk.Arguments = '--app={URL}'
$lnk.IconLocation = $ico
$lnk.Description = 'PrintFlow'
$lnk.Save()
Write-Host 'Listo: tienes PrintFlow en el escritorio.'
"""


def installer_bat(url: str) -> str:
    """.bat que ejecuta el script de PowerShell codificado (evita problemas de comillas y de política)."""
    ps = INSTALLER_PS1.replace("{URL}", url)
    enc = base64.b64encode(ps.encode("utf-16-le")).decode()
    return ("@echo off\r\nrem Crea el acceso directo de PrintFlow en el escritorio. Servidor: " + url +
            "\r\npowershell -NoProfile -ExecutionPolicy Bypass -EncodedCommand " + enc + "\r\npause\r\n")


FIELD_LABELS = {"project": "proyecto", "printer_id": "impresora", "material": "material",
                "quality": "tipo de pieza", "supports": "soportes"}


class UploadConfirm(BaseModel):
    project: str = ""
    printer_id: str = ""
    material: str = ""
    notes: str = ""
    priority: str = "Mitja"
    due_at: str = ""
    quality: str | None = None
    supports: str | None = None
    created_by: str = ""
    source_path: str = ""
    allow_duplicate: bool = False


class LinkBody(BaseModel):
    key: str | None = None  # archivo relativo a la carpeta "LCD Projects" del Drive; vacío = desvincular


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
    placement: dict | None = None


def create_app(cfg: Config | None = None, *, start_watcher: bool = True) -> FastAPI:
    cfg = cfg or load_config()
    settings.apply_saved(cfg)
    db = DB(cfg.data_dir / "printflow.db")
    formlabs = None
    if cfg.formlabs.get("enabled"):
        from .integrations.formlabs import FormlabsClient
        formlabs = FormlabsClient(cfg.formlabs["local_api"])
    ingestor = Ingestor(cfg, db, formlabs)
    mirror = ExcelMirror(cfg, db)
    watcher = None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        nonlocal watcher
        mirror.start()
        folder = cfg.resolve(cfg.server.get("watch_folder"))
        if start_watcher and folder:
            from .watcher import WatchFolder
            folder.mkdir(parents=True, exist_ok=True)
            watcher = WatchFolder(folder, ingestor)
            watcher.start()
        yield
        if watcher:
            watcher.stop()
        mirror.stop()

    app = FastAPI(title="PrintFlow", lifespan=lifespan)
    app.state.cfg, app.state.db, app.state.ingestor = cfg, db, ingestor
    app.state.mirror = mirror

    @app.get("/api/meta")
    def meta():
        drive, drive_folder = drive_projects(cfg.server.get("projects_folders"))
        return {
            "printers": [{k: p.get(k) for k in ("id", "name", "technology", "connector", "bed")} for p in cfg.printers],
            "materials": cfg.materials, "statuses": STATUSES, "priorities": PRIORITIES,
            "projects": sorted(set(drive) | set(db.distinct("project")), key=str.lower),
            "projects_folder": drive_folder, "extensions": supported_extensions(),
            "qualities": QUALITIES, "supports": SUPPORTS, "mesh_types": MESH_TYPES,
        }

    incoming = cfg.data_dir / "incoming"
    incoming.mkdir(parents=True, exist_ok=True)
    for old in incoming.glob("import-*.xlsx"):  # restos de importaciones anteriores
        try:
            old.unlink()
        except OSError:
            pass

    def _incoming_file(token: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{32}", token):
            raise HTTPException(400, "Subida no válida")
        folder = incoming / token
        files = list(folder.iterdir()) if folder.is_dir() else []
        if not files:
            raise HTTPException(404, "La subida ha caducado, vuelve a soltar el archivo")
        return files[0]

    @app.post("/api/uploads")
    async def upload(file: UploadFile = File(...)):
        """Paso 1: se sube el archivo y se devuelve lo que se ha detectado para precargar el formulario."""
        name = Path(file.filename or "archivo").name
        if not name.lower().endswith(tuple(supported_extensions())):
            raise HTTPException(400, f"Formato no soportado. Admitidos: {' '.join(supported_extensions())}")
        token = uuid.uuid4().hex
        (incoming / token).mkdir()
        dest = incoming / token / name
        with dest.open("wb") as f:
            shutil.copyfileobj(file.file, f)
        try:
            info = ingestor.inspect(dest, name)
        except Exception as e:
            shutil.rmtree(incoming / token, ignore_errors=True)
            raise HTTPException(400, f"No se ha podido leer el archivo: {e}")
        return {"token": token, **info}

    @app.post("/api/uploads/{token}/confirm")
    def confirm(token: str, data: UploadConfirm):
        """Paso 2: con impresora, material y proyecto obligatorios (y requisitos si es una pieza sin laminar)."""
        path = _incoming_file(token)
        missing = [k for k in ("project", "printer_id", "material") if not getattr(data, k)]
        is_mesh = path.suffix.lower().lstrip(".") in MESH_TYPES
        if is_mesh:
            missing += [k for k in ("quality", "supports") if not getattr(data, k)]
        if missing:
            raise HTTPException(400, "Faltan datos: " + ", ".join(FIELD_LABELS[k] for k in missing))
        printer, material = cfg.printer(data.printer_id), cfg.material(data.material)
        if not printer or not material:
            raise HTTPException(400, "Impresora o material desconocidos")
        if printer.get("technology") != material.get("technology"):
            raise HTTPException(400, f"{material['name']} no se puede usar en {printer['name']}")
        if is_mesh and (data.quality not in QUALITIES or data.supports not in SUPPORTS):
            raise HTTPException(400, "Tipo de pieza o soportes no válidos")
        if data.priority not in PRIORITIES:
            raise HTTPException(400, "Prioridad no válida")
        r = ingestor.ingest(path, original_name=path.name, project=data.project.strip(),
                            priority=data.priority, due_at=data.due_at or None, notes=data.notes or None,
                            created_by=data.created_by or None, source_path=data.source_path or None,
                            printer_id=data.printer_id, material=data.material,
                            quality=data.quality, supports=data.supports,
                            allow_duplicate=data.allow_duplicate)
        if r["duplicate"] and not data.allow_duplicate:
            return {"duplicate": True, "job": r["job"]}
        shutil.rmtree(path.parent, ignore_errors=True)
        if is_mesh and _can_prepare(r["job"]):  # STL a una Form: PreForm la lamina sola en segundo plano
            _start_prepare(r["job"]["id"], data.created_by or None)
        return r

    @app.delete("/api/uploads/{token}")
    def cancel(token: str):
        try:
            shutil.rmtree(_incoming_file(token).parent, ignore_errors=True)
        except HTTPException:
            pass
        return {"ok": True}

    @app.get("/api/jobs")
    def list_jobs(status: str = "", printer_id: str = "", material: str = "", project: str = "",
                  technology: str = "", priority: str = "", q: str = "", tag: str = "",
                  sort: str = "id", desc: bool = True, limit: int = 100000, offset: int = 0):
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
    def patch_job(job_id: int, patch: JobPatch, x_user: str | None = Header(default=None)):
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
        changes = {k: [j.get(k), v] for k, v in fields.items()
                   if k not in ("started_at", "finished_at") and j.get(k) != v and not (j.get(k) in (None, "") and v in (None, ""))}
        if fields.get("material") != j.get("material") and "material" in fields:
            fields["material_price"] = None  # material nuevo -> precio del catálogo
        if "placement" in fields:
            fields["placement"] = json.dumps(fields["placement"]) if fields["placement"] else None
        db.update(job_id, fields)
        who = unquote(x_user) if x_user else None
        if "status" in changes:
            db.log(job_id, "estado", who, {"de": changes["status"][0], "a": changes["status"][1],
                                           **({"motivo": fields.get("failure_reason")} if fields.get("failure_reason") else {})})
            changes.pop("status")
        if "status" in fields:
            changes.pop("failure_reason", None)
        if "placement" in changes:
            db.log(job_id, "posición", who, {"posición": changes.pop("placement")[1]})
        if changes:
            db.log(job_id, "editado", who, {k: {"antes": a, "ahora": b} for k, (a, b) in changes.items()})
        return ingestor.recompute(job_id)

    @app.delete("/api/jobs/{job_id}")
    def delete_job(job_id: int, x_user: str | None = Header(default=None)):
        j = _job(job_id)
        db.delete(job_id)
        db.log(job_id, "borrado", unquote(x_user) if x_user else None, {"archivo": j["file_name"]}, job_name=j["name"])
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
        p = Path(j["stored_path"] or j.get("linked_path") or "")
        if not p.is_file():
            raise HTTPException(404, "Archivo no encontrado")
        return FileResponse(p, filename=p.name if j["file_type"] == "excel" else j["file_name"])

    @app.post("/api/import/excel")
    async def import_excel(file: UploadFile = File(...), x_user: str | None = Header(default=None)):
        """Importa el histórico del Excel al Registro (se puede repetir: no duplica filas)."""
        from .import_excel import import_workbook
        if not (file.filename or "").lower().endswith((".xlsx", ".xlsm")):
            raise HTTPException(400, "Sube el Excel (.xlsx)")
        tmp = cfg.data_dir / "incoming" / f"import-{uuid.uuid4().hex}.xlsx"
        with tmp.open("wb") as f:
            shutil.copyfileobj(file.file, f)
        try:
            return import_workbook(cfg, db, tmp, who=unquote(x_user) if x_user else "Excel")
        except Exception as e:
            raise HTTPException(400, f"No se ha podido leer el Excel: {e}")
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                log.warning("No se pudo borrar %s", tmp)

    @app.get("/api/jobs/{job_id}/events")
    def job_events(job_id: int):
        return db.events(job_id)

    @app.get("/api/events")
    def all_events(limit: int = 100):
        return db.events(limit=min(limit, 1000))

    def _view_file(j: dict) -> tuple[Path | None, str | None, str]:
        """Archivo que enseña el visor: el subido o, en filas del Excel, el vinculado del Drive."""
        if j["file_type"] == "excel":
            if not j.get("linked_path"):
                return None, None, ""
            path = Path(j["linked_path"])
            return path, VIEWABLE.get(path.suffix.lower()), "lnk-" + hashlib.sha1(str(path).encode()).hexdigest()[:16]
        return Path(j["stored_path"]) if j.get("stored_path") else None, j["file_type"], j["file_hash"]

    @app.get("/api/jobs/{job_id}/preview")
    def preview(job_id: int):
        """Qué puede mostrar el visor para este trabajo (y en qué impresora está)."""
        j = _job(job_id)
        if j["file_type"] == "excel" and (not j.get("linked_path") or not j.get("link_certain")):
            _auto_link(j)
            j = _job(job_id)
        p = cfg.printer(j["printer_id"]) or {}
        path, ft, _ = _view_file(j)
        if path is not None and not path.exists():
            ft = None
        kind = ("toolpath" if ft == "gcode" else "mesh" if ft in ("stl", "3mf")
                else "image" if ft == "form" and cfg.formlabs.get("enabled") else "none")
        note = None
        if kind == "none":
            if j["file_type"] == "excel":
                note = ("Impresión del Excel antiguo: no se ha encontrado ninguna pieza en el Drive"
                        + ("" if j.get("source_path") else " (la fila no tiene ruta)") + ". Puedes elegirla en la ficha.")
            elif ft == "form":
                note = "Para ver los .form hace falta PreForm Server (formlabs.enabled)"
            else:
                note = "No hay vista para este archivo"
        return {"kind": kind, "bed": p.get("bed") or [300, 300, 300], "printer": p.get("name"),
                "printer_id": p.get("id"), "connector": p.get("connector"), "technology": j["technology"] or p.get("technology"),
                "material": j.get("material"), "placement": j.get("placement"),
                "editable": kind == "mesh", "file": path.name if path and kind != "none" else None,
                "certain": bool(j.get("link_certain")) if j["file_type"] == "excel" else True,
                "how": j.get("link_note"),
                "excel": j["file_type"] == "excel", "note": note}

    @app.get("/api/jobs/{job_id}/render.png")
    def render_png(job_id: int):
        """Imagen de un .form hecha por PreForm Server (la pieza sobre la plataforma de la Form)."""
        from .integrations.formlabs import FormlabsError
        path, ft, key = _view_file(_job(job_id))
        if ft != "form" or not path:
            raise HTTPException(400, "Solo para .form")
        try:
            mtime = int(path.stat().st_mtime)
        except OSError:
            raise HTTPException(404, "No se encuentra el .form")
        cache = cfg.data_dir / "previews" / f"{key}-{mtime}.png"
        if not cache.exists():
            try:
                _formlabs().screenshot_form(path, cache)
            except FormlabsError as e:
                raise HTTPException(502, str(e))
        return FileResponse(cache, media_type="image/png")

    @app.get("/api/jobs/{job_id}/toolpath.json")
    def toolpath(job_id: int):
        path, ft, key = _view_file(_job(job_id))
        if ft != "gcode" or not path:
            raise HTTPException(400, "Solo para gcode")
        data = cached_toolpath(path, cfg.data_dir / "previews", key)
        return Response(data, media_type="application/json")

    @app.get("/api/jobs/{job_id}/mesh.stl")
    def mesh(job_id: int):
        path, ft, key = _view_file(_job(job_id))
        if ft == "stl" and path:
            return FileResponse(path, media_type="model/stl")
        if ft == "3mf" and path:
            cache = cfg.data_dir / "previews" / f"{key}.stl"
            if not cache.exists():
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_bytes(threemf_to_stl(path))
            return FileResponse(cache, media_type="model/stl")
        raise HTTPException(400, "Sin malla para este formato")

    # ---- Piezas del Excel antiguo: buscar su archivo en el Drive ----
    index = ProjectIndex(cfg.data_dir / "drive-index")

    def _root() -> Path | None:
        return drive_root(cfg.server.get("projects_folders"))

    def _route_folder(j: dict) -> Path | None:
        return resolve_route(j.get("source_path"), cfg.server.get("projects_folders"))

    def _by_name(j: dict, wait: float = 0) -> dict:
        """Busca la pieza por nombre en todo el proyecto (para rutas que ya no existen)."""
        root = _root()
        pd = project_dir(j.get("source_path"), j.get("project"), root)
        if not pd:
            return {"project": None, "building": False, "matches": []}
        files = index.get(pd, wait=wait)
        return {"project": pd.name, "building": files is None,
                "matches": name_matches(pd, files, j["name"], root) if files is not None else []}

    def _set_link(j: dict, path: Path, how: str, who: str | None, certain: bool = True) -> None:
        root = _root()
        try:
            shown = path.resolve().relative_to(root.resolve()).as_posix()
        except (ValueError, AttributeError, OSError):
            shown = str(path)
        db.update(j["id"], {"linked_path": str(path), "placement": None, "link_certain": 1 if certain else 0,
                            "link_note": how})
        db.log(j["id"], "vinculado", who, {"archivo": shown, "cómo": how})

    def _auto_link(j: dict, wait: float = 0) -> None:
        """Busca la pieza de una fila del Excel. Primero lo seguro (mismo nombre); si no hay, la más
        parecida, que se enseña marcada como "posible" hasta que alguien la confirme."""
        root = _root()
        if not root:
            return
        folder = _route_folder(j)
        near = None
        if folder:
            try:
                near = folder.relative_to(root).as_posix()
            except ValueError:
                pass
        cands = candidates(folder, j["name"], root) if folder else []
        if (best := best_match(cands, near)):
            return _set_link(j, root / best["key"], "mismo nombre, en la carpeta de la ruta del Excel", "PrintFlow", certain=True)
        found = _by_name(j, wait) if len(_norm_name(j["name"])) >= 5 else {"matches": [], "building": False}
        if (best := best_match(found["matches"], near)):
            return _set_link(j, root / best["key"], "mismo nombre, en otra carpeta del proyecto", "PrintFlow", certain=True)
        if j.get("linked_path") and j.get("link_note"):
            return  # ya tiene una posible: no se cambia por otra posible (las antiguas, sin "cómo", se rehacen)
        if (g := best_guess(cands)):
            how = "nombre parecido, en la carpeta de la ruta"
        elif (g := best_guess(found["matches"], 50)):
            how = "nombre parecido, en otra carpeta del proyecto"
        elif (g := best_guess(cands, 0)):
            how = "ningún nombre se parece: es un archivo de la carpeta de la ruta"
        if g:
            if g.get("score", 0) >= 100:
                how = "mismo nombre, pero hay varias versiones distintas: confirma cuál es"
            _set_link(j, root / g["key"], how, "PrintFlow", certain=False)

    @app.get("/api/jobs/{job_id}/linked")
    def linked(job_id: int):
        j = _job(job_id)
        folder = _route_folder(j)
        root = _root()
        return {"route": j.get("source_path"), "folder": str(folder) if folder else None,
                "drive": bool(root), "linked": j.get("linked_path"), "certain": bool(j.get("link_certain")),
                "candidates": candidates(folder, j["name"], root)[:40] if folder else [],
                "by_name": _by_name(j) if j["file_type"] == "excel" else None}

    @app.post("/api/jobs/{job_id}/link")
    def link(job_id: int, body: LinkBody, x_user: str | None = Header(default=None)):
        j = _job(job_id)
        if j["file_type"] != "excel":
            raise HTTPException(400, "Solo para impresiones del Excel antiguo")
        who = unquote(x_user) if x_user else None
        if not body.key:
            db.update(job_id, {"linked_path": None, "placement": None, "link_certain": None})
            db.log(job_id, "desvinculado", who)
            return _job(job_id)
        root = _root()
        if not root:
            raise HTTPException(400, "El Drive no está disponible en este PC")
        root = root.resolve()
        path = (root / body.key).resolve()
        if root not in path.parents or not path.is_file() or path.suffix.lower() not in VIEWABLE:
            raise HTTPException(400, "Archivo no válido")
        _set_link(j, path, "elegido a mano", who)
        return _job(job_id)

    @app.post("/api/jobs/{job_id}/link/confirm")
    def link_confirm(job_id: int, x_user: str | None = Header(default=None)):
        j = _job(job_id)
        if not j.get("linked_path"):
            raise HTTPException(400, "No hay pieza vinculada")
        db.update(job_id, {"link_certain": 1})
        db.log(job_id, "pieza confirmada", unquote(x_user) if x_user else None,
               {"archivo": Path(j["linked_path"]).name})
        return _job(job_id)

    # ---- Laminar con el slicer real (PreForm) y comprobar la impresora. Nunca imprime. ----
    PREPARABLE = {"stl", "obj", "3mf", "step", "stp"}

    def _formlabs():
        from .integrations.formlabs import FormlabsClient
        if not cfg.formlabs.get("enabled"):
            raise HTTPException(400, "PreForm Server no está activado (formlabs.enabled en config.yaml)")
        return FormlabsClient(cfg.formlabs.get("local_api") or "http://127.0.0.1:44388")

    def _can_prepare(j: dict) -> bool:
        p = cfg.printer(j.get("printer_id")) or {}
        return bool(cfg.formlabs.get("enabled") and p.get("connector") == "formlabs" and p.get("machine_type")
                    and j.get("file_type") in PREPARABLE and j.get("stored_path"))

    def _set_state(job_id: int, **st) -> None:
        db.update(job_id, {"prepare_state": json.dumps(st, ensure_ascii=False)})

    def _start_prepare(job_id: int, who: str | None) -> None:
        _set_state(job_id, state="en curso", step="En cola")
        j = db.get(job_id)
        if j["status"] == "pendiente":
            db.update(job_id, {"status": "laminando"})
        threading.Thread(target=_prepare, args=(job_id, who), daemon=True, name=f"prepare-{job_id}").start()

    def _prepare(job_id: int, who: str | None) -> None:
        from .integrations.formlabs import LAYER_FOR_QUALITY, FormlabsError, device_summary
        j = db.get(job_id)
        printer, mat = cfg.printer(j["printer_id"]) or {}, cfg.material(j["material"]) or {}
        try:
            fl = _formlabs()
            settings_ = fl.scene_settings(printer["machine_type"], j["material"], LAYER_FOR_QUALITY.get(j.get("quality") or "", 0.1),
                                          material_code=mat.get("formlabs_code"))
            out = cfg.data_dir / "laminados" / f"{job_id:05d}_{Path(j['file_name']).stem}.form"
            rep = fl.prepare(Path(j["stored_path"]), settings_, supports=(j.get("supports") != "ninguno"), out_form=out,
                             progress=lambda step: _set_state(job_id, state="en curso", step=step))
            dev = None
            if printer.get("host"):
                _set_state(job_id, state="en curso", step="Comprobando la impresora")
                dev = device_summary(fl.device(printer["host"]), settings_["material_code"])
            warns = [w for w in (j.get("warnings") or []) if "PreForm" not in w and "laminar" not in w.lower()]
            warns += [f"PreForm: {p}" for p in rep["problems"]]
            db.update(job_id, {"volume_ml": round(rep["volume_ml"], 2) if rep["volume_ml"] is not None else None,
                               "est_time_s": rep["time_s"], "layers": rep["layers"],
                               "layer_height_mm": settings_["layer_thickness_mm"],
                               "slicer": f"PreForm {fl.version() or ''}".strip(), "print_profile": settings_.get("print_setting"),
                               "material_profile": settings_["material_code"], "prepared_path": str(out), "sliced": 1,
                               "warnings": json.dumps(warns, ensure_ascii=False),
                               "status": "pendiente" if db.get(job_id)["status"] == "laminando" else db.get(job_id)["status"]})
            ingestor.recompute(job_id)
            _set_state(job_id, state="listo", report={**rep, "settings": settings_}, printer=dev)
            db.log(job_id, "laminado", who or "PrintFlow",
                   {"slicer": "PreForm", "ml": round(rep["volume_ml"] or 0, 2), "capa": settings_["layer_thickness_mm"],
                    "material": settings_.get("label"), "tiempo_h": round((rep["time_s"] or 0) / 3600, 2)})
        except (FormlabsError, HTTPException, KeyError) as e:
            msg = e.detail if isinstance(e, HTTPException) else str(e)
            if isinstance(e, KeyError):
                msg = f"Falta en la configuración de la impresora: {e}"
            _set_state(job_id, state="error", error=msg)
            if db.get(job_id)["status"] == "laminando":
                db.update(job_id, {"status": "pendiente"})
            db.log(job_id, "error al laminar", "PrintFlow", {"motivo": msg})

    @app.post("/api/jobs/{job_id}/prepare")
    def prepare(job_id: int, x_user: str | None = Header(default=None)):
        j = _job(job_id)
        if not _can_prepare(j):
            p = cfg.printer(j.get("printer_id")) or {}
            if p.get("connector") != "formlabs":
                raise HTTPException(400, "Por ahora solo se lamina automáticamente para las Form (PreForm)")
            if j.get("file_type") not in PREPARABLE:
                raise HTTPException(400, "Solo se laminan piezas sin laminar (STL, OBJ, 3MF, STEP)")
            _formlabs()
            raise HTTPException(400, f"Falta el tipo de máquina de {p.get('name')} en Ajustes")
        _start_prepare(job_id, unquote(x_user) if x_user else None)
        return _job(job_id)

    @app.get("/api/printers/{printer_id}/status")
    def printer_status(printer_id: str):
        """Comprueba la conexión con la impresora (solo lectura)."""
        from .integrations.formlabs import FormlabsError, device_summary
        p = cfg.printer(printer_id)
        if not p:
            raise HTTPException(404, "Impresora desconocida")
        if p.get("connector") == "formlabs":
            if not p.get("host"):
                return {"online": False, "text": "Falta la IP en Ajustes"}
            try:
                return device_summary(_formlabs().device(p["host"]))
            except FormlabsError as e:
                return {"online": False, "text": str(e)}
        if p.get("connector") == "moonraker" and p.get("host"):
            import httpx
            try:
                r = httpx.get(f"http://{p['host']}/printer/info", timeout=4).json().get("result", {})
                return {"online": True, "status": r.get("state"), "text": f"Klipper: {r.get('state_message', r.get('state'))}"}
            except (httpx.HTTPError, ValueError) as e:
                return {"online": False, "text": f"No responde ({e.__class__.__name__})"}
        return {"online": None, "text": "Esta impresora no tiene conexión configurada"}

    live = LiveStatus(cfg, lambda: _formlabs() if cfg.formlabs.get("enabled") else None)

    def _fkey(name: str | None) -> str:
        return re.sub(r"[^a-z0-9]", "", (name or "").lower())

    def _live_job(printer_id: str, file: str | None) -> dict | None:
        """El trabajo de PrintFlow que corresponde al archivo que está imprimiendo la impresora."""
        fk = _fkey(file)
        if len(fk) < 4:
            return None
        best = None
        for j in db.list({"printer_id": printer_id}, limit=500):
            if j["status"] not in ("pendiente", "en_cola", "imprimiendo", "hecho") or j["file_type"] == "excel":
                continue
            for cand in (j.get("name"), Path(j.get("file_name") or "").stem):
                k = _fkey(cand)
                if len(k) >= 4 and (fk.startswith(k) or k.startswith(fk)):
                    rank = (j["status"] != "hecho", len(k))
                    if not best or rank > best[0]:
                        best = (rank, j)
        return best[1] if best else None

    def _sync_jobs(data: dict) -> None:
        """Pone en "imprimiendo" el trabajo que la impresora está haciendo y en "hecho" cuando lo termina."""
        now = datetime.now().isoformat(timespec="seconds")
        for pid, st in data["printers"].items():
            j = _live_job(pid, st.get("file")) if st.get("file") else None
            st["job_id"] = j["id"] if j else None
            if not j:
                continue
            if st["state"] in ("imprimiendo", "pausada") and j["status"] in ("pendiente", "en_cola"):
                db.update(j["id"], {"status": "imprimiendo", "started_at": j.get("started_at") or now})
                db.log(j["id"], "estado", "impresora", {"de": j["status"], "a": "imprimiendo"})
            elif st["state"] == "terminado" and j["status"] == "imprimiendo":
                db.update(j["id"], {"status": "hecho", "finished_at": now})
                db.log(j["id"], "estado", "impresora", {"de": "imprimiendo", "a": "hecho"})

    @app.get("/api/printers/live")
    def printers_live(force: bool = False):
        """Estado de todas las impresoras (solo lectura). Se guarda unos segundos."""
        data = live.get(force)
        _sync_jobs(data)
        return data

    @app.post("/api/printers/{printer_id}/webrtc")
    async def printer_webrtc(printer_id: str, request: Request):
        """Cámara de la K1 Max: pasa la oferta WebRTC del navegador a la impresora (puerto 8000) y devuelve
        su respuesta. Solo abre el vídeo; no cambia nada en la impresora."""
        import httpx
        p = cfg.printer(printer_id)
        if not p or not p.get("host") or p.get("connector") not in ("creality", "moonraker"):
            raise HTTPException(404, "Esta impresora no tiene cámara WebRTC")
        body = await request.body()
        if not body or len(body) > 65536 or not re.fullmatch(rb"[A-Za-z0-9+/=\s]+", body):
            raise HTTPException(400, "Oferta no válida")
        try:
            async with httpx.AsyncClient(timeout=6) as c:
                r = await c.post(f"http://{p['host']}:8000/call/webrtc_local", content=body,
                                 headers={"Content-Type": "plain/text"})
        except httpx.HTTPError as e:
            raise HTTPException(502, f"La cámara no responde ({e.__class__.__name__})")
        return Response(r.text, media_type="text/plain", status_code=200 if r.status_code == 200 else 502)

    @app.get("/api/settings")
    def get_settings():
        return settings.current(cfg)

    @app.put("/api/settings")
    def put_settings(body: dict):
        try:
            out = settings.save(cfg, body)
        except settings.SettingsError as e:
            raise HTTPException(400, str(e))
        mirror.schedule()  # nombres de impresoras en el Excel
        return out

    @app.get("/api/excel-mirror")
    def excel_mirror_status():
        return mirror.status()

    @app.post("/api/excel-mirror/refresh")
    def excel_mirror_refresh():
        if not mirror.enabled:
            raise HTTPException(400, "La copia en Excel no está configurada (server.excel_mirror)")
        mirror.flush()
        return mirror.status()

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

    @app.get("/instalar-printflow.bat")
    def installer(request: Request):
        """Script para los compañeros: crea un acceso directo 'PrintFlow' en el escritorio que abre
        la app en su propia ventana (Edge en modo aplicación). No instala nada más."""
        base = str(request.base_url).rstrip("/")
        return Response(installer_bat(base), media_type="application/octet-stream",
                        headers={"Content-Disposition": "attachment; filename=instalar-printflow.bat"})

    app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
    return app
