"""Lectores de archivos de slicer (patrón plugin).

Para añadir un formato nuevo: crea un módulo con una clase que herede de ``Parser``,
decórala con ``@register`` e impórtala abajo. El núcleo no cambia.
"""
from __future__ import annotations

from pathlib import Path

from ..models import JobInfo

_REGISTRY: list[type["Parser"]] = []


class Parser:
    extensions: tuple[str, ...] = ()

    @classmethod
    def can_parse(cls, path: Path) -> bool:
        return path.name.lower().endswith(cls.extensions)

    def parse(self, path: Path) -> JobInfo:  # pragma: no cover - interfaz
        raise NotImplementedError


def register(cls: type[Parser]) -> type[Parser]:
    _REGISTRY.append(cls)
    return cls


def supported_extensions() -> list[str]:
    return sorted({e for p in _REGISTRY for e in p.extensions})


def parse_file(path: str | Path) -> JobInfo:
    path = Path(path)
    for cls in _REGISTRY:
        if cls.can_parse(path):
            info = cls().parse(path)
            info.file_name = path.name
            info.sliced = info.est_time_s is not None and (
                info.filament_g is not None or info.volume_ml is not None
            )
            return info
    raise ValueError(f"Formato no soportado: {path.name}")


from . import gcode, threemf, form, stl  # noqa: E402,F401  (registra los lectores)
