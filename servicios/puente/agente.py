"""Agente del puente (Victus). Llama a AWS por HTTPS y ejecuta en el robot local lo que le piden.

    PUENTE_URL=https://<dominio>/puente  TOKEN=...  ROBOT_LOCAL=http://robot:8080  python agente.py

No abre ningun puerto. Si se corta internet, el orquestador deja de renovar el permiso y el
servicio robot (aqui, en el Victus) para el carro en 1,5 s.
"""

import base64
import http.client
import json
import os
import ssl
import sys
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from puente.logica import CABECERAS, ruta_permitida

PUENTE_URL = os.environ.get("PUENTE_URL", "").rstrip("/")
TOKEN = os.environ.get("TOKEN", "")
ROBOT_LOCAL = os.environ.get("ROBOT_LOCAL", "http://robot:8080").rstrip("/")
HILOS = int(os.environ.get("HILOS_PUENTE", "8"))


class Nube:
    """Una conexion HTTPS que se reusa (keep-alive): cada orden cuesta un viaje, no tres."""

    def __init__(self, url=PUENTE_URL):
        partes = urlsplit(url)
        self.seguro = partes.scheme == "https"
        self.host, self.puerto, self.base = partes.hostname, partes.port, partes.path.rstrip("/")
        self.conexion = None

    def _abrir(self):
        if self.seguro:
            return http.client.HTTPSConnection(self.host, self.puerto, timeout=30,
                                               context=ssl.create_default_context())
        return http.client.HTTPConnection(self.host, self.puerto, timeout=30)

    def llamar(self, ruta, cuerpo=None):
        datos = json.dumps(cuerpo).encode() if cuerpo is not None else None
        cabeceras = {"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"}
        for intento in (0, 1):
            if self.conexion is None:
                self.conexion = self._abrir()
            try:
                self.conexion.request("POST" if datos else "GET", self.base + ruta, body=datos, headers=cabeceras)
                respuesta = self.conexion.getresponse()
                bruto = respuesta.read(3_000_000)
            except (OSError, http.client.HTTPException):
                self.conexion.close()
                self.conexion = None
                if intento:
                    raise
                continue
            if respuesta.status == 204:
                return None
            if respuesta.status >= 400:
                raise HTTPError(self.base + ruta, respuesta.status, "puente", respuesta.headers, None)
            return json.loads(bruto.decode())
        return None


def ejecutar(pedido, robot=ROBOT_LOCAL):
    """Hace la peticion en el robot local. Devuelve (codigo, tipo, cuerpo_b64)."""
    ruta, metodo = pedido.get("ruta"), pedido.get("metodo")
    if not ruta_permitida(ruta) or metodo not in ("GET", "POST"):
        return 404, "application/json", base64.b64encode(b'{"sano": false, "detalle": "ruta"}').decode()
    cabeceras = {c: v for c, v in (pedido.get("cabeceras") or {}).items() if c in CABECERAS}
    cuerpo = base64.b64decode(pedido.get("cuerpo") or "")
    espera = max(0.5, min(12.0, float(pedido.get("segundos") or 5)))
    solicitud = Request(robot + ruta, data=cuerpo if metodo == "POST" else None, method=metodo, headers=cabeceras)
    try:
        with urlopen(solicitud, timeout=espera) as respuesta:
            return (respuesta.status, respuesta.headers.get("Content-Type", "application/json"),
                    base64.b64encode(respuesta.read(2_000_000)).decode())
    except HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", "application/json"), base64.b64encode(exc.read(20_000)).decode()
    except OSError:
        return 503, "application/json", base64.b64encode(b'{"sano": false, "detalle": "robot local apagado"}').decode()


def _hilo(numero):
    pausa = 1.0
    nube = Nube()
    while True:
        try:
            pedido = nube.llamar("/siguiente")
            pausa = 1.0
            if pedido is None:
                continue
            codigo, tipo, cuerpo = ejecutar(pedido)
            nube.llamar("/respuesta", {"id": pedido["id"], "codigo": codigo, "tipo": tipo, "cuerpo": cuerpo})
        except HTTPError as exc:
            if exc.code == 410:
                continue
            if exc.code == 401:
                print("puente: TOKEN rechazado por AWS", file=sys.stderr, flush=True)
            time.sleep(pausa)
            pausa = min(10.0, pausa * 2)
        except (OSError, ValueError, KeyError) as exc:
            if numero == 0:
                print("puente: sin conexion con AWS (%s)" % type(exc).__name__, file=sys.stderr, flush=True)
            time.sleep(pausa)
            pausa = min(10.0, pausa * 2)


if __name__ == "__main__":
    if not PUENTE_URL.startswith("https://") and not os.environ.get("PUENTE_INSEGURO"):
        raise SystemExit("PUENTE_URL debe ser https://<dominio>/puente")
    if not TOKEN:
        raise SystemExit("Falta TOKEN")
    print("puente: conectando a " + PUENTE_URL, flush=True)
    for i in range(HILOS):
        threading.Thread(target=_hilo, args=(i,), daemon=True).start()
    while True:
        time.sleep(3600)
