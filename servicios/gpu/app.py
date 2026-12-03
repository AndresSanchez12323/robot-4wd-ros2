"""Informa la tarjeta NVIDIA visible para este contenedor."""

import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json

PUERTO = int(os.environ.get("PUERTO", "8080"))
CAPAS = int(os.environ.get("CAPAS_EN_GPU", "99"))


# nvidia-smi durante la inferencia frena la misma GPU. Se reutiliza el nombre unos segundos.
_CACHE_SEGUNDOS = 2.0
_cache = {"hora": 0.0, "tarjeta": ""}
_candado = threading.Lock()


def leer_tarjeta():
    ahora = time.monotonic()
    with _candado:
        if ahora - _cache["hora"] < _CACHE_SEGUNDOS:
            return _cache["tarjeta"]
    try:
        resultado = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True, text=True, timeout=3, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        tarjeta = ""
    else:
        if resultado.returncode != 0:
            tarjeta = ""
        else:
            lineas = [linea.strip() for linea in resultado.stdout.splitlines() if linea.strip()]
            tarjeta = lineas[0] if lineas else ""
    with _candado:
        _cache["hora"] = time.monotonic()
        _cache["tarjeta"] = tarjeta
    return tarjeta


class GPU(BaseHTTPRequestHandler):
    def log_message(self, formato, *args):
        return

    def do_GET(self):
        if self.path.split("?", 1)[0] != "/salud":
            self.send_error(404)
            return
        tarjeta = leer_tarjeta()
        sano = bool(tarjeta) and CAPAS >= 1
        cuerpo = {
            "servicio": "gpu",
            "sano": sano,
            "dispositivo": tarjeta,
            "capas_en_gpu": CAPAS if sano else 0,
            "detalle": "gpu en uso" if sano else "gpu apagada",
        }
        datos = json.dumps(cuerpo).encode()
        self.send_response(200 if sano else 503)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(datos)))
        self.end_headers()
        self.wfile.write(datos)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PUERTO), GPU).serve_forever()
