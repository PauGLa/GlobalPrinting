"""Cliente de la Formlabs Local API (PreForm Server 3.66, API v1.0, http://127.0.0.1:44388).

Comprobado en el PC de la oficina (17/12/2026):
  POST /scene/ {machine_type, material_code, layer_thickness_mm, print_setting} -> {"id": ...}
  POST /scene/{id}/import-model/ {file}      POST /scene/{id}/auto-orient/ {models: "ALL"}
  POST /scene/{id}/auto-support/ {models}    POST /scene/{id}/auto-layout/ {models}
  GET  /scene/{id}/print-validation/         POST /scene/{id}/estimate-print-time/
  GET  /scene/{id}/  (layer_count, material_usage.volume_ml)   POST /scene/{id}/save-form/ {file}
  GET  /list-materials/   POST /discover-devices/ {timeout_seconds, ip_address}   GET /devices/
Las rutas de archivo son del PC donde corre PreForm Server (el mismo que PrintFlow).
Usar 127.0.0.1 y no "localhost": en Windows "localhost" prueba antes IPv6 y pierde ~2 s por llamada.

Este módulo NO envía nada a imprimir: el envío (/scene/{id}/print/) se añadirá aparte y con confirmación.
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import httpx

from ..models import JobInfo

_LOCK = threading.Lock()

# material_code de PreForm -> nombre en el catálogo (para leer .form)
MATERIAL_CODES = {
    "FLGPGR05": "Grey V5", "FLGPBK05": "Black V5", "FLGPCL05": "Clear V5", "FLGPWH05": "White",
    "FLGPGR": "Grey", "FLGPBK": "Black", "FLGPWH": "White", "FLGPCL": "Clear",
    "FLDRGR": "Draft V2", "FLPRGR": "Grey Pro", "FLTO15": "Tough 1500", "FLTO20": "Tough 2000",
    "FLDU": "Durable V2", "FLRG10": "Rigid 10K", "FLRG40": "Rigid 4000", "FLFL80": "Flexible 80A",
    "FLEL50": "Elastic 50A", "FLHT": "High Temp", "FLFR": "Flame Retardant",
    "FLBMBK": "Biomed Black", "FLBMWH": "Biomed White",
}
# calidad pedida al subir -> grosor de capa preferido (se usa el más cercano que admita el material)
LAYER_FOR_QUALITY = {"rigida": 0.05, "estandar": 0.1, "flexible": 0.1, "rapida": 0.15}


class FormlabsError(RuntimeError):
    pass


def _norm(s: str) -> str:
    return "".join(ch for ch in (s or "").lower() if ch.isalnum())


class FormlabsClient:
    def __init__(self, base_url: str = "http://127.0.0.1:44388", timeout: float = 600):
        self.http = httpx.Client(base_url=base_url.rstrip("/").replace("//localhost", "//127.0.0.1"), timeout=timeout)
        self._materials: tuple[float, dict] | None = None

    # ---- básico ----
    def _req(self, method: str, path: str, **kw):
        try:
            r = self.http.request(method, path, **kw)
        except httpx.HTTPError as e:
            raise FormlabsError(f"PreForm Server no responde ({e.__class__.__name__}). ¿Está en marcha?") from e
        if r.status_code >= 400:
            raise FormlabsError(f"PreForm Server {method} {path}: {r.status_code} {r.text[:300]}")
        return r.json() if r.content and r.headers.get("content-type", "").startswith("application/json") else {}

    def version(self) -> str | None:
        try:
            return self.http.get("/", timeout=3).json().get("version")
        except (httpx.HTTPError, ValueError):
            return None

    def available(self) -> bool:
        return self.version() is not None

    # ---- materiales ----
    def list_materials(self) -> dict:
        if self._materials and time.time() - self._materials[0] < 3600:
            return self._materials[1]
        data = self._req("GET", "/list-materials/")
        self._materials = (time.time(), data)
        return data

    def scene_settings(self, machine_type: str, material: str, layer_mm: float | None = None,
                       material_code: str | None = None) -> dict:
        """Ajustes de escena válidos para esa impresora y material, con la capa más cercana a la pedida."""
        options = []
        for pt in self.list_materials().get("printer_types", []):
            for m in pt.get("materials", []):
                for s in m.get("material_settings", []):
                    ss = s.get("scene_settings") or {}
                    if ss.get("machine_type") != machine_type:
                        continue
                    options.append((m.get("label", ""), ss))
        if not options:
            raise FormlabsError(f"PreForm no conoce la impresora {machine_type}")
        if material_code:
            hits = [o for o in options if o[1].get("material_code") == material_code]
        else:
            want = _norm(material)
            hits = [o for o in options if _norm(o[0]) == want]
            if not hits:  # "Grey" -> "Grey V5" si es el único de esa familia
                fam = [o for o in options if _norm(o[0]).startswith(want)]
                if len({o[1].get("material_code") for o in fam}) == 1:
                    hits = fam
        if not hits:
            labels = sorted({o[0] for o in options})
            raise FormlabsError(f"El material «{material}» no existe para esta impresora en PreForm. "
                                f"Disponibles: {', '.join(labels)}")
        target = layer_mm or 0.1

        def key(o):
            ss = o[1]
            return (abs(float(ss.get("layer_thickness_mm") or 0) - target), ss.get("print_setting") != "DEFAULT")
        label, ss = sorted(hits, key=key)[0]
        return {**ss, "layer_thickness_mm": float(ss["layer_thickness_mm"]), "label": label}

    # ---- laminar (preparar la escena) sin imprimir ----
    def prepare(self, model: Path, settings: dict, *, supports: bool = True, out_form: Path | None = None,
                progress=None) -> dict:
        step = progress or (lambda s: None)
        body = {k: settings[k] for k in ("machine_type", "material_code", "layer_thickness_mm", "print_setting")}
        with _LOCK:
            step("Creando escena")
            scene = self._req("POST", "/scene/", json=body)
            sid = scene.get("id")
            if not sid:
                raise FormlabsError("PreForm no ha devuelto el id de la escena")
            try:
                step("Importando pieza")
                imp = self._req("POST", f"/scene/{sid}/import-model/", json={"file": str(Path(model).resolve())})
                step("Orientando")
                self._req("POST", f"/scene/{sid}/auto-orient/", json={"models": "ALL"})
                if supports:
                    step("Poniendo soportes")
                    self._req("POST", f"/scene/{sid}/auto-support/", json={"models": "ALL"})
                step("Colocando en la plataforma")
                self._req("POST", f"/scene/{sid}/auto-layout/", json={"models": "ALL"})
                step("Validando")
                val = self._req("GET", f"/scene/{sid}/print-validation/")
                step("Calculando tiempo")
                est = self._req("POST", f"/scene/{sid}/estimate-print-time/")
                info = self._req("GET", f"/scene/{sid}/")
                if out_form:
                    step("Guardando .form")
                    out_form.parent.mkdir(parents=True, exist_ok=True)
                    self._req("POST", f"/scene/{sid}/save-form/", json={"file": str(out_form.resolve())})
            finally:
                try:
                    self.http.delete(f"/scene/{sid}/", timeout=10)  # liberar memoria del servidor
                except httpx.HTTPError:
                    pass
        problems = []
        for res in (val.get("per_model_results") or {}).values():
            if res.get("undersupported"):
                problems.append("zonas sin soporte suficiente")
            if res.get("cups"):
                problems.append(f"{res['cups']} ventosa(s) (cups): conviene vaciar o agujerear")
            if res.get("unsupported_minima"):
                problems.append(f"{res['unsupported_minima']} punto(s) bajos sin soporte")
        models = info.get("models") or []
        if any(m.get("in_bounds") is False for m in models):
            problems.append("la pieza no cabe en la plataforma")
        usage = info.get("material_usage") or {}
        return {"scene_id": sid, "settings": settings, "volume_ml": usage.get("volume_ml"),
                "layers": info.get("layer_count"), "time_s": est.get("total_print_time_s"),
                "problems": problems, "form": str(out_form) if out_form else None,
                "model": (imp.get("name") if isinstance(imp, dict) else None)}

    # ---- imagen de un .form (para el visor) ----
    def screenshot_form(self, form: Path, out_png: Path, size: int = 1100) -> Path:
        """PreForm abre el .form y hace una foto de las piezas con sus soportes (ajustada a las piezas)."""
        out_png.parent.mkdir(parents=True, exist_ok=True)
        with _LOCK:
            scene = self._req("POST", "/load-form/", json={"file": str(Path(form).resolve())})
            sid = scene.get("id")
            body = {"file": str(out_png.resolve()), "view_type": "ZOOM_ON_MODELS",
                    "image_size_px": size, "crop_to_models": True}
            try:
                self._req("POST", f"/scene/{sid}/save-screenshot/" if sid else "/scene/save-screenshot/", json=body)
            finally:
                if sid:
                    try:
                        self.http.delete(f"/scene/{sid}/", timeout=10)
                    except httpx.HTTPError:
                        pass
        if not out_png.exists():
            raise FormlabsError("PreForm no ha generado la imagen")
        return out_png

    # ---- impresoras ----
    def device(self, ip: str, discover: bool = True) -> dict | None:
        if discover:
            self._req("POST", "/discover-devices/", json={"timeout_seconds": 10, "ip_address": ip})
        devs = self._req("GET", "/devices/").get("devices") or []
        return next((d for d in devs if d.get("ip_address") == ip and d.get("connection_type") != "VIRTUAL"), None)

    # ---- leer .form (datos para el registro) ----
    def enrich(self, path: Path, info: JobInfo) -> JobInfo:
        """Carga el .form y rellena volumen, capas, material, capa y tiempo."""
        with _LOCK:
            s = self._req("POST", "/load-form/", json={"file": str(path.resolve())})
            sid = s.get("id")
            est = self._req("POST", f"/scene/{sid}/estimate-print-time/" if sid else "/scene/estimate-print-time/")
        settings = s.get("scene_settings") or {}
        usage = s.get("material_usage") or {}
        info.layers = s.get("layer_count") or info.layers
        if usage.get("volume_ml") is not None:
            info.volume_ml = round(float(usage["volume_ml"]), 2)
        code = settings.get("material_code") or ""
        info.material_profile = code or info.material_profile
        info.material_type = next((v for k, v in MATERIAL_CODES.items() if code.startswith(k)), code or None)
        try:
            info.layer_height_mm = float(settings.get("layer_thickness_mm"))
        except (TypeError, ValueError):
            pass
        info.print_profile = settings.get("print_setting") or info.print_profile
        info.est_time_s = est.get("total_print_time_s") or info.est_time_s
        info.warnings = [w for w in info.warnings if "PreForm" not in w and "nombre del archivo" not in w]
        return info


def device_summary(d: dict | None, want_code: str | None = None) -> dict:
    """Resumen en castellano del estado de una Form para la ficha."""
    if not d:
        return {"online": False, "text": "No se encuentra la impresora en la red"}
    out = {"online": bool(d.get("is_connected")), "id": d.get("id"), "product": d.get("product_name"),
           "status": d.get("status"), "ready": d.get("ready_to_print_now"),
           "remote_print": d.get("is_remote_print_enabled"), "firmware": d.get("firmware_version"),
           "tank": d.get("tank_material_code")}
    warns = []
    if d.get("is_remote_print_enabled") is False:
        warns.append("tiene desactivada la impresión a distancia (se activa en la pantalla de la impresora)")
    if want_code and d.get("tank_material_code") and d["tank_material_code"] != want_code:
        warns.append(f"tiene cargada {MATERIAL_CODES.get(d['tank_material_code'], d['tank_material_code'])} "
                     f"y el trabajo es {MATERIAL_CODES.get(want_code, want_code)}")
    if not d.get("ready_to_print_now"):
        warns.append(f"no está lista para imprimir ({d.get('status')})")
    out["warnings"] = warns
    out["text"] = f"{d.get('product_name')} {d.get('id')}: {d.get('status')}"
    return out
