from __future__ import annotations

from dataclasses import dataclass, field, asdict


@dataclass
class JobInfo:
    """Datos extraídos de un archivo de slicer. Todo es opcional: cada formato rellena lo que puede."""

    file_name: str = ""
    file_type: str = ""             # gcode | 3mf | form | stl
    technology: str | None = None   # fdm | resin
    slicer: str | None = None
    slicer_version: str | None = None
    printer_model: str | None = None
    printer_name: str | None = None  # nombre propio (p. ej. FuturisticHawk)
    material_type: str | None = None  # PLA, PETG, Grey Pro...
    material_profile: str | None = None
    material_color: str | None = None
    print_profile: str | None = None
    layer_height_mm: float | None = None
    nozzle_mm: float | None = None
    layers: int | None = None
    est_time_s: float | None = None
    filament_mm: float | None = None
    filament_g: float | None = None
    filament_cm3: float | None = None
    volume_ml: float | None = None
    filament_density: float | None = None
    filament_diameter: float | None = None
    sliced: bool = False            # True si trae gramos/ml y tiempo
    thumbnail_png: bytes | None = field(default=None, repr=False)
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("thumbnail_png", None)
        return d
