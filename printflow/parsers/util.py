from __future__ import annotations

import base64
import math
import re

_DUR = re.compile(r"(?:(\d+)\s*d)?\s*(?:(\d+)\s*h)?\s*(?:(\d+)\s*m(?!m))?\s*(?:(\d+)\s*s)?", re.I)


def parse_duration(text: str) -> float | None:
    """'1d 2h 7m 52s' -> segundos."""
    text = text.strip()
    if not text:
        return None
    if re.fullmatch(r"\d+(\.\d+)?", text):
        return float(text)
    m = _DUR.fullmatch(text)
    if not m or not any(m.groups()):
        return None
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return float(((d * 24 + h) * 60 + mi) * 60 + s)


def to_float(v) -> float | None:
    if v is None:
        return None
    if isinstance(v, (list, tuple)):
        v = v[0] if v else None
        if v is None:
            return None
    try:
        return float(str(v).strip().rstrip("%").split(",")[0])
    except ValueError:
        return None


def first(v):
    if isinstance(v, (list, tuple)):
        return v[0] if v else None
    return v


def mm_to_grams(length_mm: float, diameter_mm: float = 1.75, density: float = 1.24) -> float:
    area = math.pi * (diameter_mm / 2) ** 2
    return length_mm * area / 1000 * density


_THUMB = re.compile(
    r"^; ?thumbnail(?:_(\w+))? begin (\d+)x(\d+)[^\n]*\n(.*?)^; ?thumbnail(?:_\w+)? end", re.M | re.S
)


def extract_gcode_thumbnail(text: str) -> bytes | None:
    """Devuelve el PNG más grande incrustado en el gcode (formato estándar Prusa/Orca/Cura)."""
    best = None
    for m in _THUMB.finditer(text):
        if (m.group(1) or "PNG").upper() != "PNG":
            continue
        data = "".join(line.lstrip(";").strip() for line in m.group(4).splitlines())
        try:
            png = base64.b64decode(data)
        except Exception:
            continue
        size = int(m.group(2)) * int(m.group(3))
        if png.startswith(b"\x89PNG") and (best is None or size > best[0]):
            best = (size, png)
    return best[1] if best else None
