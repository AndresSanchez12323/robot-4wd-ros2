"""Servicio monitor. Es la unica fuente de salud: el gateway y el orquestador le preguntan a el."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from comun.servicio import Base, pedir, responder, servir
from monitor.logica import revisar

PUERTO = int(os.environ.get("PUERTO", "8080"))
EXIGIR_GPU = os.environ.get("EXIGIR_GPU", "1") == "1"
NOMBRES = ("gateway", "orquestador", "catalogo", "bitacora", "llm", "vlm", "gpu", "vla", "detector",
           "puente", "robot")
# puente y detector son opcionales: solo se vigilan si el despliegue los tiene.
OPCIONALES = ("puente", "detector")
DESTINOS = [(nombre, os.environ.get(nombre.upper() + "_URL", "")) for nombre in NOMBRES
            if (nombre != "gpu" or EXIGIR_GPU) and (nombre not in OPCIONALES or os.environ.get(nombre.upper() + "_URL"))]


def _consultar(url):
    return pedir(url, timeout=2.5, limite=8_000)


class Monitor(Base):
    def do_GET(self):
        if self.ruta() != "/salud":
            self.rechazar(404, "ruta")
            return
        revision = revisar(DESTINOS, _consultar)
        revision["servicios"].append({"nombre": "monitor", "sano": True, "detalle": "vigilando"})
        responder(self, 200 if revision["listo"] else 503, {"servicio": "monitor", "sano": revision["listo"], **revision})


if __name__ == "__main__":
    faltan = [nombre for nombre, url in DESTINOS if not url]
    if faltan:
        raise SystemExit("Faltan direcciones: " + ", ".join(faltan))
    servir(Monitor, PUERTO)
