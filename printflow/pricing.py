"""Precio = material + energía + amortización + mano de obra, más factor de fallo y margen."""
from __future__ import annotations

from dataclasses import dataclass, asdict

from .config import Config


@dataclass
class Price:
    material: float | None
    energy: float
    amortization: float
    labor: float
    failure: float
    margin: float
    total: float | None

    def to_dict(self):
        return {k: (round(v, 2) if isinstance(v, float) else v) for k, v in asdict(self).items()}


def material_cost(cfg: Config, material: str | None, grams: float | None, ml: float | None,
                  unit_price: float | None = None, technology: str | None = None) -> float | None:
    """Como la columna "Cost (€)" del Excel: g/1000 x €/kg (FDM) o ml/1000 x €/l (resina).
    unit_price fija el €/kg o €/l de ese trabajo (histórico); si no, se usa el del catálogo."""
    m = cfg.material(material) or {}
    price = unit_price if unit_price is not None else m.get("price")
    tech = m.get("technology") or technology
    if price is None or tech not in ("resin", "fdm"):
        return None
    qty = ml if tech == "resin" else grams
    return qty / 1000 * price if qty is not None else None


def compute_price(cfg: Config, *, material: str | None, grams: float | None, ml: float | None,
                  time_s: float | None, printer_id: str | None, labor_h: float = 0.0,
                  unit_price: float | None = None, technology: str | None = None) -> Price:
    p = cfg.pricing
    mat = material_cost(cfg, material, grams, ml, unit_price, technology)
    hours = (time_s or 0) / 3600
    printer = cfg.printer(printer_id) or {}
    energy = (printer.get("power_w") or 0) / 1000 * hours * p["energy_eur_kwh"]
    amort = hours * (printer.get("eur_per_h") or 0) + (mat or 0) * p["amortization_material_factor"]
    labor = (labor_h or 0) * p["labor_eur_h"]
    base = (mat or 0) + energy + amort + labor
    failure = base * p["failure_pct"] / 100
    margin = (base + failure) * p["margin_pct"] / 100
    total = None if mat is None else base + failure + margin
    return Price(mat, energy, amort, labor, failure, margin, total)
