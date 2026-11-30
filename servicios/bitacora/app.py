"""Servicio bitacora. Si no puede anotar, el orquestador para el carro: no hay marcha sin registro."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from bitacora.logica import Registro
from comun.servicio import Base, leer_json, responder, servir, token_valido

TOKEN = os.environ.get("TOKEN", "")
PUERTO = int(os.environ.get("PUERTO", "8080"))
registro = Registro()


class Bitacora(Base):
    def do_GET(self):
        ruta = self.ruta()
        if ruta == "/salud":
            responder(self, 200, {"servicio": "bitacora", "sano": True, "detalle": "anotando"})
            return
        if ruta not in ("/mision", "/percepcion"):
            self.rechazar(404, "ruta")
            return
        if not token_valido(self, TOKEN):
            self.rechazar(401, "token")
            return
        if ruta == "/percepcion":
            responder(self, 200, registro.percepcion("imagen=1" in self.path))
            return
        responder(self, 200, registro.leer())

    def do_POST(self):
        ruta = self.ruta()
        if ruta not in ("/publicar", "/reiniciar", "/percepcion"):
            self.rechazar(404, "ruta")
            return
        if not token_valido(self, TOKEN):
            self.rechazar(401, "token")
            return
        if ruta == "/reiniciar":
            registro.reiniciar()
            responder(self, 200, {"sano": True})
            return
        if ruta == "/percepcion":
            try:
                registro.percibir(leer_json(self, 2_500_000))
            except ValueError as exc:
                self.rechazar(400, str(exc))
                return
            responder(self, 200, {"sano": True})
            return
        try:
            registro.publicar(leer_json(self, 16_000))
        except ValueError as exc:
            self.rechazar(400, str(exc))
            return
        responder(self, 200, {"sano": True})


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("Falta TOKEN")
    servir(Bitacora, PUERTO)
