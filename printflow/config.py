from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass
class Config:
    raw: dict
    path: Path
    server: dict = field(init=False)
    pricing: dict = field(init=False)
    materials: list[dict] = field(init=False)
    printers: list[dict] = field(init=False)
    formlabs: dict = field(init=False)

    def __post_init__(self):
        r = self.raw
        self.server = {"host": "0.0.0.0", "port": 8080, "data_dir": "./data", "watch_folder": None,
                       "folder_pattern": "{project}/{technology}/{material}", "projects_folders": [],
                       **(r.get("server") or {})}
        self.pricing = {"energy_eur_kwh": 0.0, "labor_eur_h": 0.0, "amortization_material_factor": 0.0,
                        "margin_pct": 0.0, "failure_pct": 0.0, **(r.get("pricing") or {})}
        self.materials = list(r.get("materials") or [])
        self.printers = list(r.get("printers") or [])
        self.formlabs = {"local_api": "http://localhost:44388", "enabled": False, **(r.get("formlabs") or {})}

    def resolve(self, p: str | None) -> Path | None:
        if not p:
            return None
        path = Path(p)
        return path if path.is_absolute() else (self.path.parent / path).resolve()

    @property
    def data_dir(self) -> Path:
        return self.resolve(self.server["data_dir"])

    def printer(self, pid: str | None) -> dict | None:
        return next((p for p in self.printers if p["id"] == pid), None)

    def material(self, name: str | None) -> dict | None:
        return next((m for m in self.materials if m["name"] == name), None)


def load_config(path: str | os.PathLike | None = None) -> Config:
    path = Path(path or os.environ.get("PRINTFLOW_CONFIG", "config.yaml")).resolve()
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    return Config(raw=raw or {}, path=path)
