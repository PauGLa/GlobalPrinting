"""Datos para el visor 3D: recorridos del gcode por capa y malla (STL) de las piezas sin laminar."""
from __future__ import annotations

import json
import re
import struct
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

MAX_SEGMENTS = 700_000   # por encima se aligera el dibujo para que vaya fluido en cualquier PC

_WORD = re.compile(r"([GXYZEFM])\s*(-?\d*\.?\d+)", re.I)


def gcode_toolpath(path: Path) -> dict:
    """Devuelve {"z": [...], "segs": [[x0,y0,x1,y1, ...], ...]} solo con movimientos que extruyen."""
    x = y = z = e = 0.0
    abs_xyz, abs_e = True, True
    layers: dict[float, list[float]] = {}
    bed = None
    total = 0
    with path.open("r", encoding="utf-8", errors="ignore") as f:
        for raw in f:
            if raw.startswith(";"):
                if bed is None and raw.startswith("; bed_shape"):
                    pts = re.findall(r"(-?[\d.]+)x(-?[\d.]+)", raw)
                    if pts:
                        xs, ys = [float(a) for a, _ in pts], [float(b) for _, b in pts]
                        bed = [min(xs), min(ys), max(xs), max(ys)]
                continue
            line = raw.split(";", 1)[0].strip()
            if not line:
                continue
            c = line[:4].upper()
            if c.startswith(("G90",)):
                abs_xyz = True; continue
            if c.startswith("G91"):
                abs_xyz = False; continue
            if c.startswith("M82"):
                abs_e = True; continue
            if c.startswith("M83"):
                abs_e = False; continue
            if c.startswith("G92"):
                for k, v in _WORD.findall(line):
                    if k.upper() == "E":
                        e = float(v)
                continue
            if not (c.startswith(("G0", "G1", "G2", "G3")) and (len(c) < 3 or not c[2].isdigit())):
                continue
            nx, ny, nz, de = x, y, z, 0.0
            for k, v in _WORD.findall(line[2:]):
                k = k.upper(); v = float(v)
                if k == "X": nx = v if abs_xyz else x + v
                elif k == "Y": ny = v if abs_xyz else y + v
                elif k == "Z": nz = v if abs_xyz else z + v
                elif k == "E":
                    de = (v - e) if abs_e else v
                    e = v if abs_e else e + v
            if de > 0 and (nx != x or ny != y):
                layers.setdefault(round(nz, 3), []).extend((x, y, nx, ny))
                total += 1
            x, y, z = nx, ny, nz
    zs = sorted(layers)
    stride = max(1, -(-total // MAX_SEGMENTS))
    segs = []
    for zz in zs:
        s = layers[zz]
        if stride > 1:
            s = [v for i in range(0, len(s), 4 * stride) for v in s[i:i + 4]]
        segs.append([round(v, 2) for v in s])
    return {"z": zs, "segs": segs, "bed": bed, "simplified": stride > 1}


def cached_toolpath(path: Path, cache_dir: Path, key: str) -> bytes:
    cache_dir.mkdir(parents=True, exist_ok=True)
    f = cache_dir / f"{key}.json"
    if not f.exists():
        f.write_text(json.dumps(gcode_toolpath(path), separators=(",", ":")))
    return f.read_bytes()


# ---------- 3MF -> STL ----------
NS = {"m": "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"}
P_PATH = "{http://schemas.microsoft.com/3dmanufacturing/production/2015/06}path"


def _matrix(s: str | None):
    if not s:
        return (1, 0, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0)
    return tuple(float(v) for v in s.split())


def _mul(a, b):
    """Componer transformaciones 3MF (fila): primero a, luego b."""
    A = [[a[0], a[1], a[2], 0], [a[3], a[4], a[5], 0], [a[6], a[7], a[8], 0], [a[9], a[10], a[11], 1]]
    B = [[b[0], b[1], b[2], 0], [b[3], b[4], b[5], 0], [b[6], b[7], b[8], 0], [b[9], b[10], b[11], 1]]
    C = [[sum(A[i][k] * B[k][j] for k in range(4)) for j in range(4)] for i in range(4)]
    return (C[0][0], C[0][1], C[0][2], C[1][0], C[1][1], C[1][2], C[2][0], C[2][1], C[2][2], C[3][0], C[3][1], C[3][2])


def _apply(m, p):
    x, y, z = p
    return (x * m[0] + y * m[3] + z * m[6] + m[9], x * m[1] + y * m[4] + z * m[7] + m[10], x * m[2] + y * m[5] + z * m[8] + m[11])


def threemf_to_stl(path: Path) -> bytes:
    z = zipfile.ZipFile(path)
    docs: dict[str, ET.Element] = {}

    def doc(name: str) -> ET.Element:
        name = name.lstrip("/")
        if name not in docs:
            docs[name] = ET.fromstring(z.read(name))
        return docs[name]

    tris: list[tuple] = []

    def emit(model: str, obj_id: str, m, depth=0):
        if depth > 8:
            return
        root = doc(model)
        obj = root.find(f".//m:resources/m:object[@id='{obj_id}']", NS)
        if obj is None:
            return
        mesh = obj.find("m:mesh", NS)
        if mesh is not None:
            vs = [_apply(m, (float(v.get("x")), float(v.get("y")), float(v.get("z"))))
                  for v in mesh.find("m:vertices", NS)]
            for t in mesh.find("m:triangles", NS):
                tris.append((vs[int(t.get("v1"))], vs[int(t.get("v2"))], vs[int(t.get("v3"))]))
        comps = obj.find("m:components", NS)
        if comps is not None:
            for c in comps:
                emit(c.get(P_PATH) or model, c.get("objectid"), _mul(_matrix(c.get("transform")), m), depth + 1)

    main = "3D/3dmodel.model"
    for item in doc(main).find("m:build", NS):
        emit(item.get(P_PATH) or main, item.get("objectid"), _matrix(item.get("transform")))
    out = bytearray(b"PrintFlow".ljust(80, b" "))
    out += struct.pack("<I", len(tris))
    for a, b, c in tris:
        out += struct.pack("<12fH", 0, 0, 0, *a, *b, *c, 0)
    return bytes(out)
