"""Cliente mínimo de la Formlabs Local API (PreForm Server, http://localhost:44388).

Spec: https://formlabs-dashboard-api-resources.s3.amazonaws.com/formlabs-local-api-v0.8.0.html
PreForm Server trabaja sobre una única "escena": cargar un .form la reemplaza. Por eso las
llamadas van protegidas con un candado. Las rutas de archivo son del PC donde corre PreForm Server.
"""
from __future__ import annotations

import threading
from pathlib import Path

import httpx

from ..models import JobInfo

_LOCK = threading.Lock()

# material_code de PreForm -> nombre en el catálogo (se amplía según vuestros materiales)
MATERIAL_CODES = {
    "FLGPGR": "Grey", "FLGPBK": "Black", "FLGPWH": "White", "FLGPCL": "Clear",
    "FLDRGR": "Draft V2", "FLPRGR": "Grey Pro", "FLTO15": "Tough 1500", "FLTO20": "Tough 2000",
    "FLDU": "Durable V2", "FLRG10": "Rigid 10K", "FLRG40": "Rigid 4000", "FLFL80": "Flexible 80A",
    "FLEL50": "Elastic 50A", "FLHT": "High Temp", "FLFR": "Flame Retardant",
    "FLBMBK": "Biomed Black", "FLBMWH": "Biomed White",
}


class FormlabsClient:
    def __init__(self, base_url: str = "http://localhost:44388", timeout: float = 300):
        self.http = httpx.Client(base_url=base_url.rstrip("/"), timeout=timeout)

    def available(self) -> bool:
        try:
            return self.http.get("/devices/", timeout=3).status_code == 200
        except httpx.HTTPError:
            return False

    def enrich(self, path: Path, info: JobInfo) -> JobInfo:
        """Carga el .form y rellena volumen, capas, material, capa y tiempo."""
        with _LOCK:
            scene = self.http.post("/load-form/", json={"file": str(path.resolve())})
            scene.raise_for_status()
            s = scene.json()
            est = self.http.post("/scene/estimate-print-time/")
            est.raise_for_status()
        settings = s.get("scene_settings") or {}
        usage = s.get("material_usage") or {}
        info.layers = s.get("layer_count") or info.layers
        if usage.get("volume_ml") is not None:
            info.volume_ml = round(float(usage["volume_ml"]), 2)
        code = settings.get("material_code") or ""
        info.material_profile = code or info.material_profile
        info.material_type = next((v for k, v in MATERIAL_CODES.items() if code.startswith(k)), code or None)
        thick = settings.get("layer_thickness_mm")
        if isinstance(thick, (int, float)):
            info.layer_height_mm = float(thick)
        info.print_profile = settings.get("print_setting") or info.print_profile
        info.est_time_s = est.json().get("total_print_time_s") or info.est_time_s
        info.warnings = [w for w in info.warnings if "PreForm" not in w and "nombre del archivo" not in w]
        return info

    def print_scene_from_form(self, path: Path, printer: str, job_name: str) -> str:
        """Carga el .form y lo envía a la impresora (IP o nombre). Devuelve el job_id."""
        with _LOCK:
            self.http.post("/load-form/", json={"file": str(path.resolve())}).raise_for_status()
            r = self.http.post("/scene/print/", json={"printer": printer, "job_name": job_name})
            r.raise_for_status()
            return r.json().get("job_id", "")

    def device(self, device_id: str) -> dict:
        r = self.http.get(f"/devices/{device_id}/")
        r.raise_for_status()
        return r.json()
