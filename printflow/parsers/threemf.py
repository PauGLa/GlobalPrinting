"""Proyectos .3mf.

- Familia Orca (ElegooSlicer, Creality Print, OrcaSlicer, Bambu Studio): Metadata/project_settings.config.
  Si el 3mf está laminado (".gcode.3mf") trae Metadata/plate_N.gcode y se lee igual que un gcode.
- Cura: carpeta Cura/ con la máquina, el material y la calidad.
Un 3mf sin laminar no trae gramos ni tiempo: se marca como pendiente de laminar.
"""
from __future__ import annotations

import configparser
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from ..models import JobInfo
from . import Parser, register
from .gcode import parse_gcode_text
from .util import first, to_float

_APP = re.compile(rb'<metadata name="Application">([^<]*)</metadata>')


def _application(z: zipfile.ZipFile) -> tuple[str | None, str | None]:
    try:
        head = z.open("3D/3dmodel.model").read(8192)
    except KeyError:
        return None, None
    m = _APP.search(head)
    if not m:
        return None, None
    app = m.group(1).decode("utf-8", "ignore").strip()
    # "ElegooSlicer-1.5.2.2" | "Creality_Print V7.3.3.6461 Release" | "BambuStudio-02.00.00.95"
    m2 = re.match(r"(.+?)[\s\-_]+V?(\d[\d.]*)", app, re.I)
    if m2:
        return m2.group(1).replace("_", " "), m2.group(2)
    return app, None


def _orca(z: zipfile.ZipFile, info: JobInfo) -> None:
    cfg = json.loads(z.read("Metadata/project_settings.config"))
    info.technology = "fdm"
    info.printer_model = cfg.get("printer_model") or cfg.get("printer_settings_id")
    info.print_profile = cfg.get("print_settings_id")
    info.material_profile = first(cfg.get("filament_settings_id"))
    info.material_type = first(cfg.get("filament_type"))
    info.material_color = first(cfg.get("filament_colour"))
    info.layer_height_mm = to_float(cfg.get("layer_height"))
    info.nozzle_mm = to_float(cfg.get("nozzle_diameter"))
    info.filament_density = to_float(cfg.get("filament_density"))
    info.filament_diameter = to_float(cfg.get("filament_diameter"))

    # Datos de laminado (solo si el proyecto se laminó y guardó con resultados)
    try:
        root = ET.fromstring(z.read("Metadata/slice_info.config"))
        plate = root.find("plate")
        if plate is not None:
            meta = {m.get("key"): m.get("value") for m in plate.findall("metadata")}
            info.est_time_s = to_float(meta.get("prediction"))
            info.filament_g = to_float(meta.get("weight"))
    except (KeyError, ET.ParseError):
        pass

    gcodes = sorted(n for n in z.namelist() if re.fullmatch(r"Metadata/plate_\d+\.gcode", n))
    if gcodes:
        text = z.read(gcodes[0]).decode("utf-8", "ignore")
        parse_gcode_text(text, info)


def _cura(z: zipfile.ZipFile, info: JobInfo) -> None:
    info.technology = "fdm"
    info.slicer = "Cura"
    names = z.namelist()
    glob = next((n for n in names if n.endswith(".global.cfg")), None)
    if glob:
        cp = configparser.ConfigParser(interpolation=None, strict=False)
        cp.read_string(z.read(glob).decode("utf-8", "ignore"))
        info.printer_model = cp.get("general", "name", fallback=None)
    defn = next((n for n in names if n.endswith(".def.json") and "extruder" not in n), None)
    if defn and not info.printer_model:
        info.printer_model = json.loads(z.read(defn)).get("name")
    for n in names:
        if n.endswith(".inst.cfg"):
            cp = configparser.ConfigParser(interpolation=None, strict=False)
            cp.read_string(z.read(n).decode("utf-8", "ignore"))
            if cp.has_option("values", "layer_height") and info.layer_height_mm is None:
                info.layer_height_mm = to_float(cp.get("values", "layer_height"))
            if cp.has_option("metadata", "quality_type") and info.print_profile is None:
                info.print_profile = cp.get("metadata", "quality_type")
        if n.endswith(".fdm_material"):
            txt = z.read(n).decode("utf-8", "ignore")
            if m := re.search(r"<material>([^<]+)</material>", txt):
                info.material_type = m.group(1).strip()
            if m := re.search(r"<color_code>([^<]+)</color_code>", txt):
                info.material_color = m.group(1).strip()
            if m := re.search(r'<setting key="diameter">([\d.]+)', txt):
                info.filament_diameter = float(m.group(1))
            if m := re.search(r"<density>([\d.]+)</density>", txt):
                info.filament_density = float(m.group(1))
            info.material_profile = Path(n).stem.replace(".xml", "")
    m = re.search(r"_(\d\.\d+)\.inst\.cfg$", " ".join(names))
    if m:
        info.nozzle_mm = float(m.group(1))


@register
class ThreeMFParser(Parser):
    extensions = (".3mf",)

    def parse(self, path: Path) -> JobInfo:
        info = JobInfo(file_type="3mf")
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            info.slicer, info.slicer_version = _application(z)
            if "Metadata/project_settings.config" in names:
                _orca(z, info)
            elif any(n.startswith("Cura/") for n in names):
                _cura(z, info)
            else:
                info.warnings.append("3mf sin datos de slicer reconocibles")
            for thumb in ("Metadata/plate_1.png", "Metadata/thumbnail.png", "Metadata/plate_1_small.png"):
                if thumb in names:
                    info.thumbnail_png = z.read(thumb)
                    break
        if info.est_time_s is None:
            info.warnings.append("Proyecto sin laminar: faltan gramos y tiempo")
        return info
