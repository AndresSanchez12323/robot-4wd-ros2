"""Servicio puente (AWS). Para los demas servicios ES el robot: misma API en http://puente:8080.

Por dentro, cada peticion espera en una cola hasta que el agente del Victus la recoge por
/puente/siguiente (HTTPS saliente desde el Victus) y la contesta por /puente/respuesta.
Solo /puente/* se publica en internet (Caddy), y pide el TOKEN.
"""

import base64
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from comun.servicio import Base, leer_json, responder, servir, token_valido
from puente.logica import CABECERAS, Desconectado, Puente, respuesta_valida, ruta_permitida

TOKEN = os.environ.get("TOKEN", "")
PUERTO = int(os.environ.get("PUERTO", "8080"))
ESPERA_AGENTE = 20.0

puente = Puente()


def _espera(ruta):
    return 12.0 if ruta in ("/captura", "/mirar") else 6.0


class Manejador(Base):
    def do_GET(self):
        ruta = self.ruta()
        if ruta == "/puente/salud":
            victus = puente.conectado()
            responder(self, 200, {"servicio": "puente", "sano": True, "victus": victus,
                                  "detalle": "Victus conectado" if victus else "esperando al Victus"})
            return
        if ruta == "/puente/siguiente":
            if not token_valido(self, TOKEN):
                self.rechazar(401, "token")
                return
            pedido = puente.siguiente(ESPERA_AGENTE)
            if pedido is None:
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            responder(self, 200, pedido)
            return
        self._reenviar("GET")

    def do_POST(self):
        ruta = self.ruta()
        if ruta == "/puente/respuesta":
            if not token_valido(self, TOKEN):
                self.rechazar(401, "token")
                return
            try:
                datos = leer_json(self, 3_000_000)
            except ValueError as exc:
                self.rechazar(400, str(exc))
                return
            if not respuesta_valida(datos):
                self.rechazar(400, "respuesta")
                return
            entregada = puente.responder(datos["id"], datos["codigo"], datos["tipo"], datos["cuerpo"])
            responder(self, 200 if entregada else 410, {"sano": entregada})
            return
        self._reenviar("POST")

    def _reenviar(self, metodo):
        """Lado interno: orquestador, monitor y gateway llaman aqui como si fuera el robot."""
        ruta = self.ruta()
        if not ruta_permitida(ruta):
            self.rechazar(404, "ruta")
            return
        try:
            largo = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.rechazar(400, "cabecera")
            return
        if largo < 0 or largo > 100_000:
            self.rechazar(400, "tamano")
            return
        cuerpo = self.rfile.read(largo) if largo else b""
        cabeceras = {c: self.headers[c] for c in CABECERAS if self.headers.get(c)}
        try:
            codigo, tipo, datos = puente.pedir(metodo, ruta, cabeceras, base64.b64encode(cuerpo).decode(),
                                               _espera(ruta))
            bruto = base64.b64decode(datos, validate=True)
        except Desconectado:
            responder(self, 503, {"servicio": "robot", "sano": False, "detalle": "Victus desconectado del puente"})
            return
        except TimeoutError:
            responder(self, 504, {"servicio": "robot", "sano": False, "detalle": "el Victus no respondio a tiempo"})
            return
        except ValueError:
            responder(self, 502, {"servicio": "robot", "sano": False, "detalle": "respuesta rota del Victus"})
            return
        self.send_response(codigo)
        self.send_header("Content-Type", tipo or "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(bruto)))
        self.end_headers()
        self.wfile.write(bruto)


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("Falta TOKEN")
    servir(Manejador, PUERTO)
