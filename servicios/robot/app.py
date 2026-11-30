"""Servicio robot. Es el unico que habla con el ESP32-S3.

El firmware cuenta cualquier GET /estado como latido del operador. Por eso este servicio
no mueve el carro sin un permiso vigente del orquestador: cuando el permiso vence, manda
parar. Si este servicio se apaga, nadie consulta /estado y el firmware para en 1,2 s.
"""

import base64
import json
import os
import sys
import threading
import time
from urllib.request import Request, urlopen

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from comun.servicio import Base, al_apagar, leer_json, responder, servir, token_valido
from robot.logica import ACCIONES, Permiso, captura_valida, en_marcha, resumen_lidar, robot_util

TOKEN = os.environ.get("TOKEN", "")
CARRO_URL = os.environ.get("CARRO_URL", "").rstrip("/")
PUERTO = int(os.environ.get("PUERTO", "8080"))
PERMISO_SEGUNDOS = float(os.environ.get("PERMISO_SEGUNDOS", "1.5"))
CADENCIA = 0.4

permiso = Permiso(PERMISO_SEGUNDOS)
candado = threading.Lock()
ultimo = {"estado": None, "hora": 0.0}


def _leer_carro(timeout=1.5):
    try:
        with urlopen(CARRO_URL + "/estado", timeout=timeout) as respuesta:
            estado = json.loads(respuesta.read(200_000).decode())
    except (OSError, ValueError, json.JSONDecodeError):
        estado = None
    if not isinstance(estado, dict):
        estado = None
    with candado:
        ultimo["estado"] = estado
        ultimo["hora"] = time.monotonic()
    return estado


def _reciente(edad=1.5):
    with candado:
        if ultimo["estado"] is not None and time.monotonic() - ultimo["hora"] < edad:
            return ultimo["estado"]
    return None


def _mandar(accion):
    solicitud = Request(CARRO_URL + "/mision?accion=" + accion, data=b"", method="POST", headers={"X-Robot": "1"})
    with urlopen(solicitud, timeout=2) as respuesta:
        respuesta.read(200)


def _parar():
    try:
        _mandar("parar")
        return True
    except (OSError, ValueError):
        return False


def _guardia():
    """Mantiene fresco el estado y para el carro si se mueve sin permiso."""
    while True:
        estado = _leer_carro()
        if permiso.recien_vencido() or (not permiso.vigente() and en_marcha(estado)):
            _parar()
        time.sleep(CADENCIA)


def _captura():
    with urlopen(CARRO_URL + "/captura", timeout=5) as respuesta:
        bruto = respuesta.read(1_300_000)
        tipo = respuesta.headers.get_content_type()
    if not captura_valida(tipo, bruto):
        raise ValueError("captura")
    return base64.b64encode(bruto).decode("ascii")


class Robot(Base):
    def do_GET(self):
        ruta = self.ruta()
        if ruta == "/salud":
            estado = _reciente()
            sano = robot_util(estado)
            responder(self, 200 if sano else 503, {
                "servicio": "robot", "sano": sano,
                "detalle": "carro listo" if sano else "carro sin permiso o sin enlace",
            })
            return
        if not token_valido(self, TOKEN):
            self.rechazar(401, "token")
            return
        if ruta == "/telemetria":
            estado = _reciente()
            if estado is None:
                responder(self, 200, {"conectado": False})
                return
            responder(self, 200, {"conectado": True, "listo": robot_util(estado), "permiso_mision": permiso.vigente(),
                                  "estado": {k: v for k, v in estado.items() if k != "mapa"},
                                  "lidar": resumen_lidar(estado)})
            return
        if ruta == "/estado":
            estado = _leer_carro()
            if estado is None:
                self.rechazar(503, "carro sin enlace")
                return
            responder(self, 200, {"sano": robot_util(estado), "estado": estado, "lidar": resumen_lidar(estado)})
            return
        if ruta == "/captura":
            try:
                imagen = _captura()
            except (OSError, ValueError):
                self.rechazar(503, "sin captura")
                return
            responder(self, 200, {"sano": True, "imagen": imagen})
            return
        self.rechazar(404, "ruta")

    def do_POST(self):
        ruta = self.ruta()
        if not token_valido(self, TOKEN):
            self.rechazar(401, "token")
            return
        if ruta == "/permiso":
            permiso.renovar()
            responder(self, 200, {"sano": True, "segundos": PERMISO_SEGUNDOS})
            return
        if ruta == "/soltar":
            permiso.soltar()
            responder(self, 200 if _parar() else 503, {"sano": True, "detalle": "permiso suelto"})
            return
        if ruta != "/orden":
            self.rechazar(404, "ruta")
            return
        try:
            accion = leer_json(self, 1_000).get("accion")
        except ValueError as exc:
            self.rechazar(400, str(exc))
            return
        if accion not in ACCIONES:
            self.rechazar(400, "accion")
            return
        if accion == "parar":
            responder(self, 200 if _parar() else 503, {"sano": True, "detalle": "STOP"})
            return
        if not permiso.vigente():
            self.rechazar(409, "sin permiso del orquestador")
            return
        try:
            _mandar(accion)
        except (OSError, ValueError):
            self.rechazar(503, "el carro rechazo la orden")
            return
        responder(self, 200, {"sano": True, "detalle": accion})


if __name__ == "__main__":
    if not TOKEN or not CARRO_URL:
        raise SystemExit("Falta TOKEN o CARRO_URL")
    al_apagar(_parar)
    threading.Thread(target=_guardia, daemon=True).start()
    servir(Robot, PUERTO)
