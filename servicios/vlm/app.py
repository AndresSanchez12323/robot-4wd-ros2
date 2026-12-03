"""Servicio VLM. Si se le exige la GPU y esa no responde, no mira la camara."""

import os
import sys
import threading
import time
import traceback

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from comun.servicio import Base, leer_json, responder, servir, token_valido
from vlm.logica import FALLAS_MODELO, consultar, gpu_exigida_lista, jpeg_valido, mensaje, pedir_modelo, ver

TOKEN = os.environ.get("TOKEN", "")
MODELO_URL = os.environ.get("MODELO_URL", "").rstrip("/")
GPU_URL = os.environ.get("GPU_URL", "").rstrip("/")
EXIGIR_GPU = os.environ.get("EXIGIR_GPU", "1") == "1"
PUERTO = int(os.environ.get("PUERTO", "8080"))


# Cada foto no debe volver a preguntar a la GPU y al modelo: esa consulta corre en paralelo
# con el monitor y, si se repite, le quita tiempo a la inferencia.
_CACHE_SEGUNDOS = 2.0
_cache = {"hora": 0.0, "sano": False, "gpu": {}}
_candado = threading.Lock()


def _salud():
    ahora = time.monotonic()
    with _candado:
        if ahora - _cache["hora"] < _CACHE_SEGUNDOS:
            return _cache["sano"], _cache["gpu"]
    gpu_ok, gpu = gpu_exigida_lista(EXIGIR_GPU, GPU_URL)
    modelo_ok = bool(MODELO_URL) and consultar(MODELO_URL, "/health", 2) is not None
    sano = gpu_ok and modelo_ok
    with _candado:
        _cache["hora"] = time.monotonic()
        _cache["sano"] = sano
        _cache["gpu"] = gpu
    return sano, gpu


class VLM(Base):
    def do_GET(self):
        if self.path.split("?", 1)[0] != "/salud":
            self.rechazar(404, "ruta")
            return
        sano, gpu = _salud()
        responder(self, 200 if sano else 503, {
            "servicio": "vlm", "sano": sano, "gpu": gpu,
            "detalle": "camara lista" if sano else "vlm incompleto",
        })

    def do_POST(self):
        if self.path.split("?", 1)[0] != "/ver":
            self.rechazar(404, "ruta")
            return
        if not token_valido(self, TOKEN):
            self.rechazar(401, "token")
            return
        sano, _gpu = _salud()
        if not sano:
            self.rechazar(503, "vlm incompleto")
            return
        try:
            datos = leer_json(self, 2_000_000)
        except ValueError as exc:
            self.rechazar(400, str(exc))
            return
        # objeto vacio: camara en vivo, detecta todo sin buscar nada en particular.
        objeto, imagen = datos.get("objeto", ""), datos.get("imagen")
        pistas = datos.get("pistas") if isinstance(datos.get("pistas"), list) else []
        if not isinstance(objeto, str) or len(objeto) > 40 or not jpeg_valido(imagen):
            self.rechazar(400, "objeto o imagen")
            return
        try:
            visto = ver(lambda cuerpo: pedir_modelo(MODELO_URL, cuerpo), mensaje(objeto.strip(), imagen, pistas))
        except FALLAS_MODELO as exc:
            print("vlm: el modelo fallo:", "".join(traceback.format_exception_only(exc)).strip(), file=sys.stderr, flush=True)
            self.rechazar(503, "el modelo de vision no respondio")
            return
        responder(self, 200, {"servicio": "vlm", "sano": True, **visto})


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("Falta TOKEN")
    servir(VLM, PUERTO)
