"""Asigna impresora y material del catálogo a partir de lo que trae el archivo."""
from __future__ import annotations

from .config import Config
from .models import JobInfo


def _norm(s: str | None) -> str:
    return (s or "").lower().replace("_", " ").replace("-", " ")


def match_printer(cfg: Config, info: JobInfo) -> str | None:
    hay = _norm(f"{info.printer_model} {info.printer_name} {info.print_profile}")
    best = None
    for p in cfg.printers:
        for m in p.get("match") or [p.get("name", "")]:
            if m and _norm(m) in hay and (best is None or len(m) > best[0]):
                best = (len(m), p["id"])   # el texto más largo gana (Form 4L antes que Form 4)
    return best[1] if best else None


COLOR_TOLERANCE = 90


def _hex_distance(a: str, b: str) -> int:
    try:
        ra, rb = int(a.lstrip("#")[:6], 16), int(b.lstrip("#")[:6], 16)
    except ValueError:
        return 10**9
    return sum(abs(((ra >> s) & 255) - ((rb >> s) & 255)) for s in (16, 8, 0))


def match_material(cfg: Config, info: JobInfo) -> str | None:
    tech = info.technology
    cands = [m for m in cfg.materials if not tech or m.get("technology") == tech]
    hay = _norm(f"{info.material_profile} {info.material_type}")
    # 1) nombre exacto del catálogo dentro del perfil (p. ej. "PLA Negre")
    named = [m for m in cands if _norm(m["name"]) in hay]
    if named:
        return max(named, key=lambda m: len(m["name"]))["name"]
    # 2) por tipo; si hay varios, por color
    typed = [m for m in cands if _norm(m.get("type")) and _norm(m.get("type")) in hay]
    if not typed:
        return None
    longest = max(len(m.get("type", "")) for m in typed)
    typed = [m for m in typed if len(m.get("type", "")) == longest]
    if len(typed) > 1 and info.material_color:
        # Solo si el color del slicer se parece de verdad (los perfiles suelen traer colores por defecto)
        colored = [m for m in typed if m.get("color")]
        if colored:
            best = min(colored, key=lambda m: _hex_distance(m["color"], info.material_color))
            if _hex_distance(best["color"], info.material_color) <= COLOR_TOLERANCE:
                return best["name"]
    default = next((m for m in typed if m.get("default")), typed[0])
    return default["name"]
