"""Servicio catalogo. Sin el no hay lugares que pedir ni nombres que reconocer."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from catalogo.logica import abrir, anotar_palabra, nombre_visto, pistas_de
from comun.servicio import Base, leer_json, responder, servir, token_valido

TOKEN = os.environ.get("TOKEN", "")
PUERTO = int(os.environ.get("PUERTO", "8080"))
CATALOGO, RUTA = abrir()


class Catalogo(Base):
    def do_GET(self):
        ruta = self.ruta()
        if ruta == "/salud":
            responder(self, 200, {"servicio": "catalogo", "sano": True,
                                  "detalle": str(len(CATALOGO)) + " lugares"})
            return
        if ruta != "/catalogo":
            self.rechazar(404, "ruta")
            return
        if not token_valido(self, TOKEN):
            self.rechazar(401, "token")
            return
        responder(self, 200, {"servicio": "catalogo", "sano": True, "catalogo": CATALOGO})

    def do_POST(self):
        ruta = self.ruta()
        if ruta not in ("/pistas", "/reconocer", "/anotar"):
            self.rechazar(404, "ruta")
            return
        if not token_valido(self, TOKEN):
            self.rechazar(401, "token")
            return
        try:
            datos = leer_json(self, 4_000)
        except ValueError as exc:
            self.rechazar(400, str(exc))
            return
        destino = datos.get("destino")
        if not isinstance(destino, str) or not destino.strip():
            self.rechazar(400, "destino")
            return
        if ruta == "/pistas":
            responder(self, 200, {"sano": True, "pistas": pistas_de(destino, CATALOGO)})
            return
        if ruta == "/anotar":
            nuevo = anotar_palabra(destino, CATALOGO, RUTA)
            responder(self, 200, {"sano": True, "nuevo": nuevo, "total": len(CATALOGO)})
            return
        responder(self, 200, {"sano": True, "objeto": nombre_visto(destino, datos.get("visto"), CATALOGO)})


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("Falta TOKEN")
    servir(Catalogo, PUERTO)
