"""Ajustes editables desde la app (Ajustes): precios, materiales e impresoras.

Se guardan en <data_dir>/ajustes.json y mandan sobre config.yaml. Así config.yaml queda como valores
de partida y todo lo que se cambia desde la web vive junto a la base de datos (no va a GitHub).
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .config import Config

PRICING_KEYS = {
    "labor_eur_h": "Mano de obra (€/h)",
    "amortization_material_factor": "Amortización (× coste de material)",
    "energy_eur_kwh": "Luz (€/kWh, 0 = no se cobra)",
    "failure_pct": "Margen por fallos (%)",
    "margin_pct": "Margen comercial (%)",
}
TECHS = ("fdm", "resin")
CONNECTORS = ("moonraker", "creality", "formlabs", "octoprint", "usb_export", "ninguno")
_ID = re.compile(r"^[a-z0-9_-]{1,30}$")
_IP = re.compile(r"^[A-Za-z0-9.\-:]{1,100}$")
_COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")


class SettingsError(ValueError):
    pass


def path(cfg: Config) -> Path:
    return cfg.data_dir / "ajustes.json"


def apply_saved(cfg: Config) -> None:
    p = path(cfg)
    if p.exists():
        _apply(cfg, json.loads(p.read_text(encoding="utf-8")))


def current(cfg: Config) -> dict:
    return {"pricing": {k: cfg.pricing.get(k, 0) for k in PRICING_KEYS}, "pricing_labels": PRICING_KEYS,
            "materials": cfg.materials, "printers": cfg.printers, "technologies": TECHS, "connectors": CONNECTORS}


def save(cfg: Config, data: dict) -> dict:
    clean = {"pricing": _pricing(data.get("pricing") or {}),
             "materials": _materials(data.get("materials") or []),
             "printers": _printers(data.get("printers") or [])}
    p = path(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)
    _apply(cfg, clean)
    return current(cfg)


def _apply(cfg: Config, data: dict) -> None:
    if data.get("pricing"):
        cfg.pricing.update(data["pricing"])
    if data.get("materials"):
        cfg.materials[:] = data["materials"]
    if data.get("printers"):
        cfg.printers[:] = data["printers"]


def _num(v, what: str, allow_none: bool = False) -> float | None:
    if v in (None, "") and allow_none:
        return None
    try:
        n = float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        raise SettingsError(f"{what}: tiene que ser un número") from None
    if n < 0:
        raise SettingsError(f"{what}: no puede ser negativo")
    return n


def _text(v) -> str:
    return str(v or "").strip()


def _pricing(d: dict) -> dict:
    return {k: _num(d.get(k, 0), label) for k, label in PRICING_KEYS.items()}


def _materials(items: list) -> list[dict]:
    out, seen = [], set()
    for m in items:
        name = _text(m.get("name"))
        if not name:
            raise SettingsError("Hay un material sin nombre")
        if name.lower() in seen:
            raise SettingsError(f"Material repetido: {name}")
        seen.add(name.lower())
        tech = _text(m.get("technology"))
        if tech not in TECHS:
            raise SettingsError(f"{name}: elige FDM o resina")
        row = {"name": name, "technology": tech, "type": _text(m.get("type")) or name,
               "price": _num(m.get("price"), f"Precio de {name}", allow_none=True)}
        color = _text(m.get("color"))
        if color:
            if not _COLOR.match(color):
                raise SettingsError(f"{name}: el color tiene que ser tipo #000000")
            row["color"] = color.upper()
        if m.get("density") not in (None, ""):
            row["density"] = _num(m.get("density"), f"Densidad de {name}")
        if _text(m.get("formlabs_code")):
            row["formlabs_code"] = _text(m.get("formlabs_code"))
        if m.get("default"):
            row["default"] = True
        out.append(row)
    if not out:
        raise SettingsError("Tiene que haber al menos un material")
    return out


def _printers(items: list) -> list[dict]:
    out, seen = [], set()
    for p in items:
        pid = _text(p.get("id")).lower()
        name = _text(p.get("name"))
        if not _ID.match(pid):
            raise SettingsError(f"Impresora {name or '?'}: el código solo puede tener letras, números, - y _")
        if pid in seen:
            raise SettingsError(f"Código de impresora repetido: {pid}")
        seen.add(pid)
        if not name:
            raise SettingsError(f"Impresora {pid}: falta el nombre")
        tech = _text(p.get("technology"))
        if tech not in TECHS:
            raise SettingsError(f"{name}: elige FDM o resina")
        conn = _text(p.get("connector")) or "ninguno"
        if conn not in CONNECTORS:
            raise SettingsError(f"{name}: conexión no válida")
        host = _text(p.get("host"))
        if host and not _IP.match(host):
            raise SettingsError(f"{name}: IP no válida")
        bed = p.get("bed") or [0, 0, 0]
        if len(bed) != 3:
            raise SettingsError(f"{name}: el volumen de impresión necesita ancho, fondo y alto")
        match = p.get("match") or [name]
        if isinstance(match, str):
            match = [s.strip() for s in match.split(",")]
        row = {"id": pid, "name": name, "technology": tech, "connector": conn,
               "match": [s for s in (_text(x) for x in match) if s] or [name],
               "bed": [_num(b, f"Volumen de {name}") for b in bed],
               "power_w": _num(p.get("power_w") or 0, f"Potencia de {name}"),
               "eur_per_h": _num(p.get("eur_per_h") or 0, f"€/h de {name}")}
        if host:
            row["host"] = host
        if _text(p.get("machine_type")):
            row["machine_type"] = _text(p.get("machine_type"))
        out.append(row)
    if not out:
        raise SettingsError("Tiene que haber al menos una impresora")
    return out
