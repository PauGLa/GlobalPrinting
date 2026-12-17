"""Flujo de entrada: archivo -> lectura -> impresora/material -> coste -> almacén -> base de datos."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
from datetime import datetime
from pathlib import Path

from .config import Config
from .db import DB
from .matching import match_material, match_printer
from .parsers import parse_file
from .pricing import compute_price

log = logging.getLogger("printflow")

_PROJECT_IN_PATH = re.compile(r"LCD Projects[\\/]+([^\\/]+)", re.I)
_SAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def guess_project(source_path: str | None) -> str | None:
    """'G:\\Unitats compartides\\LCD Projects\\SUMI LABS - I85\\03_Modelat' -> 'SUMI LABS - I85'."""
    if source_path and (m := _PROJECT_IN_PATH.search(source_path)):
        return m.group(1).strip()
    return None


def _safe(part: str | None, default: str = "sin_asignar") -> str:
    part = _SAFE.sub("_", (part or "").strip()).strip(". ")
    return part or default


class Ingestor:
    def __init__(self, cfg: Config, db: DB, formlabs=None):
        self.cfg, self.db, self.formlabs = cfg, db, formlabs
        self.files_dir = cfg.data_dir / "files"
        self.thumbs_dir = cfg.data_dir / "thumbs"
        self.files_dir.mkdir(parents=True, exist_ok=True)
        self.thumbs_dir.mkdir(parents=True, exist_ok=True)

    def ingest(self, path: Path, *, original_name: str | None = None, project: str | None = None,
               priority: str = "Mitja", tags: str = "", due_at: str | None = None,
               created_by: str | None = None, source_path: str | None = None,
               notes: str | None = None, allow_duplicate: bool = False,
               printer_id: str | None = None, material: str | None = None,
               quality: str | None = None, supports: str | None = None) -> dict:
        path = Path(path)
        name = original_name or path.name
        digest = file_hash(path)
        dups = self.db.find_by_hash(digest)
        if dups and not allow_duplicate:
            return {"duplicate": True, "job": dups[0]}

        info = parse_file(path)
        info.file_name = name
        if info.file_type == "form" and info.volume_ml is None:
            if m := re.search(r"(\d+(?:[.,]\d+)?)\s*ml", Path(name).stem, re.I):
                info.volume_ml = float(m.group(1).replace(",", "."))
                info.warnings.append("ml tomados del nombre del archivo")
        if info.file_type == "form" and self.formlabs is not None:
            try:
                self.formlabs.enrich(path, info)
            except Exception as e:  # PreForm Server no disponible: seguimos con lo que hay
                info.warnings.append(f"No se pudo consultar PreForm: {e}")
        info.sliced = info.est_time_s is not None and (info.filament_g is not None or info.volume_ml is not None)

        printer_id = printer_id or match_printer(self.cfg, info)
        if printer_id and not info.technology:
            info.technology = (self.cfg.printer(printer_id) or {}).get("technology")
        material = material or match_material(self.cfg, info)
        if info.file_type in ("stl", "obj", "step", "stp"):
            info.warnings = [w for w in info.warnings if "elige impresora" not in w]
            info.warnings.append("Pendiente de laminar con el slicer")
        project = project or guess_project(source_path) or None
        price = compute_price(self.cfg, material=material, grams=info.filament_g, ml=info.volume_ml,
                              time_s=info.est_time_s, printer_id=printer_id)
        if material is None:
            info.warnings.append("Material sin identificar: elígelo en la ficha")
        elif price.material is None and info.file_type not in ("stl", "obj", "step", "stp") and info.sliced:
            info.warnings.append("Falta el precio del material o los gramos/ml")

        stored = self._store(path, name, project, info.technology, material, printer_id)
        thumb = None
        if info.thumbnail_png:
            thumb = f"{digest}.png"
            (self.thumbs_dir / thumb).write_bytes(info.thumbnail_png)

        row = {
            "created_by": created_by, "name": Path(name).stem, "file_name": name,
            "file_type": info.file_type, "file_hash": digest, "stored_path": str(stored),
            "source_path": source_path, "project": project, "priority": priority, "tags": tags,
            "status": "pendiente", "technology": info.technology, "slicer": info.slicer,
            "slicer_version": info.slicer_version, "printer_model": info.printer_model,
            "printer_id": printer_id, "material": material, "material_type": info.material_type,
            "material_profile": info.material_profile, "material_color": info.material_color,
            "print_profile": info.print_profile, "layer_height_mm": info.layer_height_mm,
            "nozzle_mm": info.nozzle_mm, "layers": info.layers, "est_time_s": info.est_time_s,
            "filament_mm": info.filament_mm, "filament_g": info.filament_g, "volume_ml": info.volume_ml,
            "sliced": int(info.sliced), "cost_material": price.material, "cost_total": price.total,
            "cost_detail": json.dumps(price.to_dict()),
            "requested_at": datetime.now().date().isoformat(), "due_at": due_at,
            "thumbnail": thumb, "warnings": json.dumps(info.warnings, ensure_ascii=False), "notes": notes,
            "quality": quality, "supports": supports,
        }
        job_id = self.db.insert(row)
        self.db.log(job_id, "creado", created_by, {"archivo": name, "impresora": printer_id, "material": material,
                                                   "proyecto": project}, job_name=row["name"])
        log.info("Importado %s como trabajo %s", name, job_id)
        return {"duplicate": bool(dups), "job": self.db.get(job_id)}

    def inspect(self, path: Path, original_name: str | None = None) -> dict:
        """Lee el archivo sin guardarlo: lo que detecta para precargar el formulario de subida."""
        info = parse_file(path)
        name = original_name or path.name
        if info.file_type == "form" and info.volume_ml is None:
            if m := re.search(r"(\d+(?:[.,]\d+)?)\s*ml", Path(name).stem, re.I):
                info.volume_ml = float(m.group(1).replace(",", "."))
        printer_id = match_printer(self.cfg, info)
        if printer_id and not info.technology:
            info.technology = (self.cfg.printer(printer_id) or {}).get("technology")
        dups = self.db.find_by_hash(file_hash(path))
        return {
            "file_name": name, "file_type": info.file_type, "technology": info.technology,
            "slicer": info.slicer, "printer_model": info.printer_model, "printer_id": printer_id,
            "material": match_material(self.cfg, info), "material_profile": info.material_profile,
            "filament_g": info.filament_g, "volume_ml": info.volume_ml, "est_time_s": info.est_time_s,
            "sliced": info.est_time_s is not None, "needs_slicing": info.file_type in ("stl", "obj", "step", "stp"),
            "project": None, "duplicate_of": dups[0]["id"] if dups else None,
        }

    def _store(self, src: Path, name: str, project, technology, material, printer_id) -> Path:
        now = datetime.now()
        rel = self.cfg.server["folder_pattern"].format(
            project=_safe(project), technology=_safe(technology), material=_safe(material),
            printer=_safe(printer_id), year=now.year, month=f"{now.month:02d}")
        dest_dir = self.files_dir / Path(*[_safe(p) for p in Path(rel).parts])
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / _safe(name, "archivo")
        i = 1
        while dest.exists():
            dest = dest_dir / f"{Path(name).stem}_{i}{Path(name).suffix}"
            i += 1
        shutil.copy2(src, dest)
        return dest

    def recompute(self, job_id: int) -> dict:
        """Recalcula el coste tras cambiar material, impresora, gramos o mano de obra."""
        j = self.db.get(job_id)
        price = compute_price(self.cfg, material=j["material"], grams=j["filament_g"], ml=j["volume_ml"],
                              time_s=j["est_time_s"], printer_id=j["printer_id"], labor_h=j["labor_h"] or 0,
                              unit_price=j.get("material_price"), technology=j.get("technology"))
        self.db.update(job_id, {"cost_material": price.material, "cost_total": price.total,
                                "cost_detail": json.dumps(price.to_dict())})
        return self.db.get(job_id)
