"""Importa el histórico del Excel "Impressió 3D Lúcid" (hojas RESINA, FDM y Delphos) al Registro.

Uso: python -m printflow.import_excel "Impressió 3D Lúcid.xlsx" [--config config.yaml]
También desde la web: Registro > Importar Excel. Se puede repetir: las filas ya importadas se saltan.
"""
from __future__ import annotations

import argparse
import json
import re
import warnings
from datetime import date, datetime

import openpyxl

from .config import Config, load_config
from .db import DB
from .ingest import guess_project
from .pricing import compute_price

STATUS = {"fet": "hecho", "failed": "fallido", "en marxa": "imprimiendo", "pendent": "pendiente",
          "pendiente": "pendiente", "fallido": "fallido", "hecho": "hecho"}
PRIORITY = {"alta": "Alta", "mitja": "Mitja", "mitjana": "Mitja", "media": "Mitja", "baixa": "Baixa", "baja": "Baixa"}
PRINTER = {"elegoo": "giga", "creality": "k1max", "form4l": "form4l", "form 4l": "form4l", "form4": "form4l",
           "form3": "form3", "form 3": "form3", "form2": "form2", "form 2": "form2", "formlabs 2": "form2",
           "artillery": "x1"}
ALIASES = {"silicone 40av": "Silicone 40A", "rigid 10k": "Rigid 10K"}
_TIME = re.compile(r"(?:(\d+)\s*d)?\s*(?:(\d+)\s*h)?\s*(?:(\d+)\s*(?:m|'|´|min)?)?", re.I)


def _date(v) -> str | None:
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, str) and (m := re.match(r"(\d{1,2})/(\d{1,2})/(\d{2,4})", v.strip())):
        d, mo, y = (int(x) for x in m.groups())
        y = y + 2000 if y < 100 else y
        try:
            return date(y, mo, d).isoformat()
        except ValueError:
            return None
    return None


def parse_time(v) -> float | None:
    """'1d8h9m', "5h58'", '2d12h23´', '25 h' -> segundos."""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v) * 3600
    m = _TIME.fullmatch(str(v).strip())
    if not m or not any(m.groups()):
        return None
    d, h, mi = (int(x or 0) for x in m.groups())
    return float(((d * 24 + h) * 60 + mi) * 60)


def _num(v) -> float | None:
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None


def _material(cfg: Config, raw, tech: str | None) -> str | None:
    if not raw:
        return None
    raw = str(raw).strip()
    key = raw.lower()
    if key in ALIASES:
        return ALIASES[key]
    for m in cfg.materials:
        if m["name"].lower() == key and (not tech or m.get("technology") == tech):
            return m["name"]
    return raw  # se conserva tal cual (p. ej. "Grey V5") para no perder el dato


def _excel_unit_price(r: dict) -> float | None:
    """€/l o €/kg que aplicó el Excel en esa fila (Cost / cantidad x 1000). Así el coste del histórico
    es exactamente el del Excel, aunque la fila use un precio distinto del catálogo (p. ej. =0.13*ml)."""
    cost = r.get("cost (€)")
    amount = _num(r.get("ml") if "ml" in r else r.get("g") if "g" in r else r.get("ml   /   g"))
    if isinstance(cost, (int, float)) and not isinstance(cost, bool) and amount:
        return cost / amount * 1000
    return None


def _fix_price(cfg: Config, db: DB, job: dict, unit: float | None) -> bool:
    """Reimportar corrige el coste de filas ya importadas (sin tocar nada más)."""
    if unit is None or job.get("material_price") is not None:
        return False
    db.update(job["id"], {"material_price": unit})
    price = compute_price(cfg, material=job["material"], grams=job["filament_g"], ml=job["volume_ml"],
                          time_s=job["est_time_s"], printer_id=job["printer_id"], labor_h=job.get("labor_h") or 0,
                          unit_price=unit, technology=job["technology"])
    db.update(job["id"], {"cost_material": price.material, "cost_total": price.total,
                          "cost_detail": json.dumps(price.to_dict())})
    return True


def _rows(ws, header_row: int = 1):
    heads = [str(c.value).strip().lower() if c.value is not None else "" for c in ws[header_row]]
    for i, row in enumerate(ws.iter_rows(min_row=header_row + 1, values_only=True), start=header_row + 1):
        yield i, {h: v for h, v in zip(heads, row) if h}


def import_workbook(cfg: Config, db: DB, path, who: str = "Excel") -> dict:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    try:
        return _import(cfg, db, wb, who)
    finally:
        wb.close()  # en Windows, si no se cierra, el archivo queda bloqueado


def _import(cfg: Config, db: DB, wb, who: str) -> dict:
    stats = {"importadas": 0, "ya_estaban": 0, "precios_corregidos": 0, "por_hoja": {}}
    for sheet in wb.sheetnames:
        ws = wb[sheet]
        head = [str(c.value or "").strip().lower() for c in next(ws.iter_rows(min_row=1, max_row=1))]
        if not ({"nom", "name"} & set(head)):
            continue
        is_delphos = "name" in head
        tech_default = "resin" if sheet.upper().startswith("RESIN") else "fdm" if sheet.upper() == "FDM" else None
        n = 0
        for i, r in _rows(ws):
            name = r.get("nom") or r.get("name")
            if not name or str(name).startswith("="):
                continue
            key = f"excel:{sheet}:{i}"
            if old := db.find_by_hash(key):
                stats["ya_estaban"] += 1
                if _fix_price(cfg, db, old[0], _excel_unit_price(r)):
                    stats["precios_corregidos"] += 1
                continue
            printer_raw = str(r.get("printer") or "").strip().lower()
            printer_id = PRINTER.get(printer_raw)
            tech = (cfg.printer(printer_id) or {}).get("technology") if printer_id else tech_default
            mat_raw = r.get("resina") if not is_delphos else r.get("material")
            material = _material(cfg, mat_raw, tech)
            if tech is None and material and cfg.material(material):
                tech = cfg.material(material).get("technology")
            amount = _num(r.get("ml") if "ml" in r else r.get("g") if "g" in r else r.get("ml   /   g"))
            grams = amount if tech == "fdm" else None
            ml = amount if tech == "resin" else None
            time_s = parse_time(r.get("time"))
            status_raw = str(r.get("estat") or r.get("status") or "").strip().lower()
            status = STATUS.get(status_raw, "hecho")
            prio = PRIORITY.get(str(r.get("prioritat") or r.get("priority") or "").strip().lower(), "Mitja")
            route = r.get("ruta") or r.get("route")
            project = r.get("projecte") or (guess_project(route) if route else None) or (sheet if is_delphos else None)
            if is_delphos and project == sheet:
                project = guess_project(route) or "DELPHOS - H91"
            tags = ",".join(str(r[k]).strip() for k in ("fase", "unit", "kit") if r.get(k))
            failure = r.get("impressió")
            failure = str(failure).strip() if failure and str(failure).strip() else None
            notes = [f"Importado del Excel (hoja {sheet}, fila {i})"]
            warns = []
            if not status_raw:
                warns.append("Estado no indicado en el Excel")
            unit = _excel_unit_price(r)
            price = compute_price(cfg, material=material, grams=grams, ml=ml, time_s=time_s, printer_id=printer_id,
                                  unit_price=unit, technology=tech)
            row = {
                "created_at": (_date(r.get("demanat")) or _date(r.get("started")) or date.today().isoformat()) + "T00:00:00",
                "created_by": "Excel", "name": str(name).strip(), "file_name": str(name).strip(), "file_type": "excel",
                "file_hash": key, "source_path": route, "project": project, "priority": prio, "tags": tags,
                "status": status, "failure_reason": failure, "technology": tech, "printer_id": printer_id,
                "material": material, "filament_g": grams, "volume_ml": ml, "est_time_s": time_s,
                "cost_material": price.material, "cost_total": price.total, "cost_detail": json.dumps(price.to_dict()),
                "material_price": unit,
                "requested_at": _date(r.get("demanat")), "due_at": _date(r.get("entrega desitjada")),
                "started_at": _date(r.get("iniciat") or r.get("started")),
                "finished_at": _date(r.get("entrega prevista") or r.get("delivered")),
                "warnings": json.dumps(warns, ensure_ascii=False), "notes": " · ".join(notes),
            }
            job_id = db.insert(row)
            db.log(job_id, "importado", who, {"hoja": sheet, "fila": i}, job_name=row["name"])
            n += 1
        stats["por_hoja"][sheet] = n
        stats["importadas"] += n
    return stats


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("excel")
    ap.add_argument("--config", default=None)
    args = ap.parse_args()
    cfg = load_config(args.config)
    print(import_workbook(cfg, DB(cfg.data_dir / "printflow.db"), args.excel))


if __name__ == "__main__":
    main()
