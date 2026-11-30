"""Servidor y cliente HTTP compartidos por los microservicios."""

import hmac
import json
import signal
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def leer_json(handler, limite):
    try:
        largo = int(handler.headers.get("Content-Length", "0"))
    except ValueError as exc:
        raise ValueError("cabecera") from exc
    if largo < 0 or largo > limite:
        raise ValueError("tamano")
    bruto = handler.rfile.read(largo) if largo else b""
    try:
        datos = json.loads(bruto.decode("utf-8")) if bruto else {}
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("json") from exc
    if not isinstance(datos, dict):
        raise ValueError("objeto")
    return datos


def responder(handler, codigo, cuerpo):
    datos = json.dumps(cuerpo, ensure_ascii=False).encode("utf-8")
    handler.send_response(codigo)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Content-Length", str(len(datos)))
    handler.end_headers()
    handler.wfile.write(datos)


def token_valido(handler, esperado):
    recibido = handler.headers.get("Authorization", "")
    if not esperado or not recibido.startswith("Bearer "):
        return False
    return hmac.compare_digest(recibido[7:].encode(), esperado.encode())


def _decodificar(bruto):
    if not bruto:
        return None
    try:
        datos = json.loads(bruto.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        return None
    return datos if isinstance(datos, dict) else None


def pedir(url, cuerpo=None, token="", timeout=2.5, limite=1_000_000, cabeceras=None):
    """Llama a otro microservicio. Devuelve (codigo, datos); codigo 0 si no contesto."""
    datos = json.dumps(cuerpo).encode() if cuerpo is not None else None
    encabezado = {"Accept": "application/json"}
    if cuerpo is not None:
        encabezado["Content-Type"] = "application/json"
    if token:
        encabezado["Authorization"] = "Bearer " + token
    if cabeceras:
        encabezado.update(cabeceras)
    solicitud = Request(url, data=datos, headers=encabezado, method="POST" if cuerpo is not None else "GET")
    try:
        with urlopen(solicitud, timeout=timeout) as respuesta:
            return respuesta.status, _decodificar(respuesta.read(limite))
    except HTTPError as exc:
        try:
            return exc.code, _decodificar(exc.read(8000))
        except OSError:
            return exc.code, None
    except (OSError, ValueError):
        return 0, None


def al_apagar(accion):
    """docker stop manda SIGTERM: se ejecuta la accion (p. ej. parar el carro) y se sale."""
    def manejar(_senal, _marco):
        try:
            accion()
        finally:
            sys.exit(0)
    signal.signal(signal.SIGTERM, manejar)


def servir(manejador, puerto):
    ThreadingHTTPServer(("0.0.0.0", puerto), manejador).serve_forever()


class Base(BaseHTTPRequestHandler):
    def log_message(self, formato, *args):
        return

    def ruta(self):
        return self.path.split("?", 1)[0]

    def rechazar(self, codigo, detalle):
        responder(self, codigo, {"sano": False, "detalle": detalle})
