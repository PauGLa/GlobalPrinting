"""PreForm .form (Formlabs). Es un binario propio: aquí solo se leen la versión de PreForm,
la impresora y el tipo de máquina. Volumen, capas y tiempo los da la Formlabs Local API
(ver printflow.integrations.formlabs). Si el nombre lleva los ml ("KEYA_11.40ml"), se usan como respaldo."""
from __future__ import annotations

import re
from pathlib import Path

from ..models import JobInfo
from . import Parser, register

MAGIC = b"Formlabs Form"
_ML_IN_NAME = re.compile(r"(\d+(?:[.,]\d+)?)\s*ml", re.I)

# machine_type -> modelo
MACHINE_TYPES = {
    "FORM-2-0": "Form 2", "FRML-2-0": "Form 2",
    "FORM-3-0": "Form 3", "FRML-3-0": "Form 3", "FORM-3-1": "Form 3+", "FRML-3-1": "Form 3+",
    "FORM-3L-0": "Form 3L", "FRML-3L-0": "Form 3L",
    "FRML-4-0": "Form 4", "FORM-4-0": "Form 4",
}


def _str_after(data: bytes, key: bytes, window: int = 24) -> str | None:
    """Las cadenas van codificadas como 0x0D + longitud + texto."""
    i = data.find(key)
    if i < 0:
        return None
    j = i + len(key)
    k = data.find(b"\r", j, j + window)
    while k != -1:
        n = data[k + 1] if k + 1 < len(data) else 0
        val = data[k + 2:k + 2 + n]
        if n and all(32 <= c < 127 for c in val):
            text = val.decode()
            if text not in ("id", "serial_number"):
                return text
        k = data.find(b"\r", k + 1, j + window)
    return None


@register
class FormParser(Parser):
    extensions = (".form",)

    def parse(self, path: Path) -> JobInfo:
        info = JobInfo(file_type="form", technology="resin", slicer="PreForm")
        size = path.stat().st_size
        with path.open("rb") as f:  # los metadatos están al principio y al final
            data = f.read(400_000)
            if size > 400_000:
                f.seek(max(400_000, size - 4_000_000))
                data += f.read()
        if MAGIC not in data[:64]:
            info.warnings.append("No parece un archivo .form de PreForm")
            return info
        info.slicer_version = _str_after(data, b"build_version")
        serial = _str_after(data, b"serial_number")          # p. ej. "Form4L-FuturisticHawk"
        machine = _str_after(data, b"machine_type", window=32)
        if serial and "-" in serial:
            model, name = serial.split("-", 1)
            info.printer_model = re.sub(r"^Form(\d)", r"Form \1", model)
            info.printer_name = name
        if machine and not info.printer_model:
            info.printer_model = MACHINE_TYPES.get(machine, machine)
        if m := _ML_IN_NAME.search(path.stem):
            info.volume_ml = float(m.group(1).replace(",", "."))
            info.warnings.append("ml tomados del nombre del archivo")
        info.warnings.append("Tiempo y capas pendientes de PreForm (Local API)")
        return info
