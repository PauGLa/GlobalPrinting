"""STL / OBJ / STEP: piezas sin laminar. La app las lamina con el slicer real (paso de laminado)."""
from __future__ import annotations

from pathlib import Path

from ..models import JobInfo
from . import Parser, register


@register
class MeshParser(Parser):
    extensions = (".stl", ".obj", ".step", ".stp")

    def parse(self, path: Path) -> JobInfo:
        info = JobInfo(file_type=path.suffix.lower().lstrip("."))
        info.warnings.append("Pieza sin laminar: elige impresora, material y requisitos")
        return info
