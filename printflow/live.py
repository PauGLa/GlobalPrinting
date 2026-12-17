"""Estado en vivo de las impresoras (SOLO LECTURA: aquí nunca se envía, pausa ni cancela nada).

Cada conector devuelve el mismo diccionario:
  online, state (imprimiendo | pausada | libre | terminado | error | desconectada | ...),
  text, file, progress (0-1), elapsed_s, remaining_s, temps {boquilla, cama}
"""
from __future__ import annotations

import base64
import json
import os
import socket
import struct
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import PurePosixPath

import httpx

TIMEOUT = 4
CACHE_S = 8

_KLIPPER_STATE = {"printing": "imprimiendo", "paused": "pausada", "standby": "libre", "complete": "terminado",
                  "cancelled": "cancelada", "error": "error"}


def _remaining(progress: float | None, elapsed: float | None, total_est: float | None) -> float | None:
    if total_est and elapsed is not None:
        return max(0.0, total_est - elapsed)
    if progress and progress > 0.02 and elapsed:
        return elapsed / progress - elapsed
    return None


def moonraker(host: str, client: httpx.Client | None = None) -> dict:
    """Klipper + Moonraker (OrangeStorm Giga, K1 Max con root)."""
    c = client or httpx.Client(timeout=TIMEOUT)
    base = host if host.startswith("http") else f"http://{host}"
    q = "print_stats&display_status&virtual_sdcard&extruder&heater_bed"
    st = c.get(f"{base}/printer/objects/query?{q}").json()["result"]["status"]
    ps, ds, sd = st.get("print_stats") or {}, st.get("display_status") or {}, st.get("virtual_sdcard") or {}
    state = _KLIPPER_STATE.get(ps.get("state"), ps.get("state") or "desconocido")
    progress = ds.get("progress") if ds.get("progress") is not None else sd.get("progress")
    elapsed = ps.get("print_duration")
    fname = ps.get("filename") or None
    total = None
    if fname and state in ("imprimiendo", "pausada"):
        try:
            meta = c.get(f"{base}/server/files/metadata", params={"filename": fname}).json().get("result") or {}
            total = meta.get("estimated_time")
        except (httpx.HTTPError, ValueError):
            pass
    ex, bed = st.get("extruder") or {}, st.get("heater_bed") or {}
    camera = None
    try:
        cams = c.get(f"{base}/server/webcams/list").json()["result"].get("webcams") or []
        cam = next((w for w in cams if w.get("enabled", True)), None)
        if cam:
            url = cam.get("stream_url") or cam.get("snapshot_url") or ""
            camera = {"kind": "mjpeg", "url": url if url.startswith("http") else base + url}
    except (httpx.HTTPError, ValueError, KeyError):
        pass
    return {"online": True, "camera": camera, "state": state, "text": ps.get("message") or None,
            "file": PurePosixPath(fname).name if fname else None, "progress": progress,
            "elapsed_s": elapsed, "remaining_s": _remaining(progress, elapsed, total) if state in ("imprimiendo", "pausada") else None,
            "temps": {"boquilla": ex.get("temperature"), "cama": bed.get("temperature")}}


# ---- Creality (K1 Max sin root): WebSocket propio en el puerto 9999 ----
# Al conectar manda el estado completo y luego solo lo que cambia. Solo escuchamos: no se envía nada.
_CREALITY_STATE = {0: "libre", 1: "imprimiendo", 2: "terminado", 3: "error", 4: "cancelada", 5: "pausada"}


def _ws_messages(host: str, port: int = 9999, listen_s: float = 1.5, timeout: float = TIMEOUT) -> list[dict]:
    """Cliente WebSocket mínimo (sin dependencias): abre, escucha unos instantes y cierra."""
    sock = socket.create_connection((host, port), timeout=timeout)
    try:
        key = base64.b64encode(os.urandom(16)).decode()
        sock.sendall((f"GET / HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                raise ConnectionError("cerrado en el saludo")
            buf += chunk
        head, buf = buf.split(b"\r\n\r\n", 1)
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise ConnectionError("no es un WebSocket")
        out, end = [], time.time() + listen_s
        sock.settimeout(0.3)
        while time.time() < end:
            while len(buf) >= 2:
                b1, b2 = buf[0], buf[1]
                n, i = b2 & 0x7F, 2
                if n == 126:
                    if len(buf) < 4:
                        break
                    n, i = struct.unpack(">H", buf[2:4])[0], 4
                elif n == 127:
                    if len(buf) < 10:
                        break
                    n, i = struct.unpack(">Q", buf[2:10])[0], 10
                if len(buf) < i + n:
                    break
                payload, buf = buf[i:i + n], buf[i + n:]
                if b1 & 0x0F == 1:
                    try:
                        msg = json.loads(payload.decode("utf-8", "replace"))
                        if isinstance(msg, dict):
                            out.append(msg)
                    except ValueError:
                        pass
            if out and "printProgress" in out[0] and time.time() > end - listen_s + 0.6:
                break  # ya tenemos el estado completo
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                continue
            if not chunk:
                break
            buf += chunk
        return out
    finally:
        try:
            sock.sendall(b"\x88\x82" + os.urandom(4) + b"\x00\x00")  # cierre educado (enmascarado)
        except OSError:
            pass
        sock.close()


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def creality(host: str) -> dict:
    msgs = _ws_messages(host)
    if not msgs:
        raise ConnectionError("sin datos")
    st: dict = {}
    for m in msgs:
        st.update(m)
    code = st.get("state")
    state = _CREALITY_STATE.get(code, f"estado {code}")
    progress = _num(st.get("printProgress"))
    fname = st.get("printFileName") or None
    err = (st.get("err") or {}).get("errcode") if isinstance(st.get("err"), dict) else None
    return {"online": True, "state": state, "text": f"código de error {err}" if err else None,
            "camera": {"kind": "webrtc_creality"} if st.get("video") else None,
            "file": PurePosixPath(fname).name if fname else None,
            "progress": progress / 100 if progress is not None else None,
            "elapsed_s": _num(st.get("printJobTime")),
            "remaining_s": _num(st.get("printLeftTime")) if state in ("imprimiendo", "pausada") else None,
            "layer": [st.get("layer"), st.get("TotalLayer")] if st.get("TotalLayer") else None,
            "temps": {"boquilla": _num(st.get("nozzleTemp")), "cama": _num(st.get("bedTemp0"))}}


def formlabs(device: dict | None) -> dict:
    """Formlabs, a partir de lo que PreForm Server ya sabe de la impresora (GET /devices/)."""
    if not device:
        return {"online": False, "state": "desconectada", "text": "PreForm no la encuentra"}
    status = (device.get("status") or "").upper()
    job = device.get("print_job") or device.get("current_print_job") or {}
    if not device.get("is_connected"):
        state = "desconectada"
    elif status in ("READY TO PRINT", "IDLE"):
        state = "libre"
    elif status == "NOT READY":
        state = "no_lista"
    elif "PAUSE" in status:
        state = "pausada"
    elif "ERROR" in status:
        state = "error"
    elif "PRINTING" in status:
        state = "imprimiendo"
    else:
        state = "libre"
    left = (device.get("estimated_print_time_remaining_ms") or 0) / 1000
    if left and state == "libre":
        state = "imprimiendo"
    texts = {"READY TO PRINT": "Lista para imprimir", "IDLE": "En reposo", "NOT READY": "No está lista"}
    return {"online": bool(device.get("is_connected")), "state": state,
            "text": texts.get(status, device.get("status")) if state != "imprimiendo" else None,
            "file": (job.get("name") or job.get("print_name")) if isinstance(job, dict) else None,
            "progress": None, "elapsed_s": None, "remaining_s": left or None,
            "temps": None, "tank": device.get("tank_material_code")}


class LiveStatus:
    """Pregunta a todas las impresoras a la vez y guarda la respuesta unos segundos, para que
    muchos navegadores abiertos no multipliquen las consultas."""

    def __init__(self, cfg, formlabs_client=None):
        self.cfg = cfg
        self.formlabs_client = formlabs_client  # función que devuelve el FormlabsClient o None
        self._lock = threading.Lock()
        self._at = 0.0
        self._data: dict = {}
        self._g2_ok: set[str] = set()

    def _one(self, p: dict, fl_devices) -> dict:
        conn, host = p.get("connector"), p.get("host")
        try:
            if conn == "creality" and host:
                return self._go2rtc(p, creality(host))
            if conn == "moonraker" and host:
                try:
                    return moonraker(host)
                except (httpx.HTTPError, ValueError, KeyError) as e:
                    if isinstance(e, httpx.ConnectTimeout):
                        raise
                    try:  # p. ej. la K1 Max sin root: no tiene Moonraker pero sí el WebSocket de Creality
                        return self._go2rtc(p, creality(host))
                    except (OSError, ConnectionError):
                        raise e
            if conn == "formlabs" and host:
                if fl_devices is None:
                    return {"online": None, "state": "sin_datos", "text": "PreForm Server no está disponible"}
                return formlabs(next((d for d in fl_devices if d.get("ip_address") == host
                                      and d.get("connection_type") != "VIRTUAL"), None))
        except (httpx.HTTPError, OSError, ValueError, KeyError, TypeError) as e:
            why = "no se puede contactar" if isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout, socket.timeout, TimeoutError, ConnectionRefusedError)) else e.__class__.__name__
            return {"online": False, "state": "desconectada", "text": f"No responde ({why})"}
        if conn in ("moonraker", "creality", "formlabs") and not host:
            return {"online": None, "state": "sin_datos", "text": "Falta la IP en Ajustes"}
        return {"online": None, "state": "sin_datos", "text": "Sin red: se imprime con USB o tarjeta"}

    def _go2rtc(self, p: dict, st: dict) -> dict:
        """La cámara WebRTC de Creality no la entienden los navegadores actuales: si hay go2rtc en el PC,
        se le pide a él (que sí sabe hablar con la K1) y el navegador la ve desde go2rtc."""
        g = self.cfg.server.get("go2rtc") or {}
        if not (st.get("camera") and g.get("url")):
            return st
        name = p["id"]
        if name not in self._g2_ok:
            try:
                httpx.put(f"{g['url'].rstrip('/')}/api/streams", timeout=3, params={
                    "name": name, "src": f"webrtc:http://{p['host']}:8000/call/webrtc_local#format=creality"})
                self._g2_ok.add(name)
            except httpx.HTTPError:
                return st  # go2rtc apagado: se queda el intento directo
        st["camera"] = {"kind": "go2rtc", "src": name, "port": int(g.get("port") or 1984)}
        return st

    def get(self, force: bool = False) -> dict:
        with self._lock:
            if not force and time.time() - self._at < CACHE_S:
                return self._data
            fl_devices = None
            printers = self.cfg.printers
            if any(p.get("connector") == "formlabs" for p in printers) and self.formlabs_client:
                try:
                    fl = self.formlabs_client()
                    fl_devices = fl._req("GET", "/devices/").get("devices") or [] if fl else None
                except Exception:  # PreForm apagado: el resto sigue funcionando
                    fl_devices = None
            with ThreadPoolExecutor(max_workers=8) as ex:
                res = dict(zip([p["id"] for p in printers], ex.map(lambda p: self._one(p, fl_devices), printers)))
            self._data = {"at": time.time(), "printers": res}
            self._at = time.time()
            return self._data

