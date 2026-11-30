"""Apaga cada microservicio en plena marcha y comprueba que el carro queda quieto.

Arranca los procesos reales (los mismos app.py e index.js de los contenedores) en este
equipo. El ESP32-S3 y llama.cpp se simulan: el carro falso imita el corte del firmware
cuando pasan 1,2 s sin GET /estado. No usa la red del carro ni mueve motores.

    python pruebas/test_apagar.py
"""

import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

RAIZ = Path(__file__).resolve().parents[1]
TOKEN = "token-de-prueba-0123456789"
JPEG = b"\xff\xd8" + b"\x10" * 300 + b"\xff\xd9"
MOVER = ("explorar", "avanzar", "girar_izquierda", "girar_derecha")
HAY_GATEWAY = shutil.which("node") and (RAIZ / "gateway" / "node_modules").is_dir()


def puerto_libre():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Carro:
    """ESP32-S3 simulado."""

    def __init__(self):
        self.candado = threading.Lock()
        self.accion = "parar"
        self.latido = 0.0
        self.ordenes = []

    def _vencer(self):
        if self.accion != "parar" and time.monotonic() - self.latido > 1.2:
            self.accion = "parar"
            self.ordenes.append((time.monotonic(), "corte_firmware"))

    def moviendo(self):
        with self.candado:
            self._vencer()
            return self.accion != "parar"

    def movimientos_desde(self, desde):
        with self.candado:
            return [accion for hora, accion in self.ordenes if hora >= desde and accion in MOVER]

    def manejador(self):
        carro = self

        class Manejador(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                return

            def _enviar(self, tipo, datos):
                self.send_response(200)
                self.send_header("Content-Type", tipo)
                self.send_header("Content-Length", str(len(datos)))
                self.end_headers()
                self.wfile.write(datos)

            def do_GET(self):
                if self.path == "/captura":
                    self._enviar("image/jpeg", JPEG)
                    return
                with carro.candado:
                    carro._vencer()
                    carro.latido = time.monotonic()
                    activa = int(carro.accion != "parar")
                estado = {"version": "1.6", "enlace": 1, "imu": 1, "lidar": 1, "configurada": 1, "permiso": 1,
                          "operador": 1, "activa": activa, "moviendo": activa, "ultimaParada": "Ninguna",
                          "frente": 0, "radio": 150, "horario": 1, "mapa": [2000] * 72}
                self._enviar("application/json", json.dumps(estado).encode())

            def do_POST(self):
                accion = self.path.split("accion=", 1)[-1]
                with carro.candado:
                    carro.accion = accion
                    carro.ordenes.append((time.monotonic(), accion))
                self._enviar("text/plain", b"ok")

        return Manejador


class Modelo(BaseHTTPRequestHandler):
    """llama.cpp simulado: el LLM pide la gaseosa y la camara nunca la ve, asi sigue explorando."""

    def log_message(self, *_args):
        return

    def _json(self, datos):
        cuerpo = json.dumps(datos).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)

    def do_GET(self):
        self._json({"status": "ok"})

    def do_POST(self):
        bruto = self.rfile.read(int(self.headers.get("Content-Length", "0"))).decode()
        if "image_url" in bruto:
            texto = '{"objetos":[{"etiqueta":"silla","bbox_2d":[100,200,400,900],"es_objetivo":false}]}'
        else:
            texto = '{"objetivos":[5]}'
        self._json({"choices": [{"message": {"content": texto}}]})


class _Silencioso(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, _pedido, _direccion):
        return


def _servidor(manejador):
    servidor = _Silencioso(("127.0.0.1", 0), manejador)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    return servidor


class Pila:
    """Todos los microservicios del Victus y de AWS, cada uno en su proceso."""

    def __init__(self):
        self.carro = Carro()
        self.servidores = [_servidor(self.carro.manejador()), _servidor(Modelo)]
        carro_url = "http://127.0.0.1:%d" % self.servidores[0].server_port
        modelo_url = "http://127.0.0.1:%d" % self.servidores[1].server_port
        nombres = ["catalogo", "robot", "bitacora", "vla", "llm", "vlm", "monitor", "orquestador"]
        if HAY_GATEWAY:
            nombres.append("gateway")
        self.puertos = {nombre: puerto_libre() for nombre in nombres}
        url = {nombre: "http://127.0.0.1:%d" % puerto for nombre, puerto in self.puertos.items()}
        comun = {"TOKEN": TOKEN, "PYTHONPATH": str(RAIZ), "PYTHONDONTWRITEBYTECODE": "1", "EXIGIR_GPU": "0"}
        extra = {
            "robot": {"CARRO_URL": carro_url},
            "llm": {"MODELO_URL": modelo_url},
            "vlm": {"MODELO_URL": modelo_url},
            "monitor": {nombre.upper() + "_URL": direccion for nombre, direccion in url.items() if nombre != "monitor"},
            "orquestador": {clave + "_URL": url[clave.lower()] for clave in
                            ("LLM", "VLM", "VLA", "ROBOT", "CATALOGO", "BITACORA", "MONITOR")},
            "gateway": {"ORQUESTADOR_URL": url["orquestador"], "MONITOR_URL": url["monitor"],
                        "BITACORA_URL": url["bitacora"], "ROBOT_URL": url["robot"],
                        "CATALOGO_URL": url["catalogo"]},
        }
        if not HAY_GATEWAY:
            extra["monitor"]["GATEWAY_URL"] = url["orquestador"]
        self.url = url
        self.procesos = {}
        for nombre in nombres:
            entorno = dict(os.environ, **comun, **extra.get(nombre, {}), PUERTO=str(self.puertos[nombre]))
            if nombre == "gateway":
                orden = ["node", "index.js"]
                carpeta = RAIZ / "gateway"
            else:
                orden = [sys.executable, "-u", str(RAIZ / nombre / "app.py")]
                carpeta = RAIZ
            self.procesos[nombre] = subprocess.Popen(orden, cwd=carpeta, env=entorno,
                                                     stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

    def salud(self):
        try:
            with urlopen(self.url["monitor"] + "/salud", timeout=6) as respuesta:
                return json.loads(respuesta.read())
        except URLError as exc:
            if hasattr(exc, "read"):
                return json.loads(exc.read())
            return None
        except OSError:
            return None

    def esperar_lista(self, limite=25):
        fin = time.monotonic() + limite
        while time.monotonic() < fin:
            datos = self.salud()
            if datos and datos.get("listo"):
                return True
            time.sleep(0.3)
        caidos = {nombre: p.stderr.read().decode()[-400:] for nombre, p in self.procesos.items() if p.poll() is not None}
        raise AssertionError("la pila no quedo lista: %s / %s" % (self.salud(), caidos))

    def iniciar(self, texto="ve a la gaseosa"):
        cuerpo = json.dumps({"texto": texto}).encode()
        solicitud = Request(self.url["orquestador"] + "/api/mision", data=cuerpo, method="POST", headers={
            "Content-Type": "application/json", "Authorization": "Bearer " + TOKEN, "X-Entrada": "graphql"})
        with urlopen(solicitud, timeout=5) as respuesta:
            assert respuesta.status == 202

    def esperar_marcha(self, limite=15):
        fin = time.monotonic() + limite
        while time.monotonic() < fin:
            if self.carro.moviendo():
                return
            time.sleep(0.05)
        raise AssertionError("el carro nunca arranco")

    def apagar(self, nombre):
        self.procesos[nombre].kill()
        self.procesos[nombre].wait(5)

    def cerrar(self):
        for proceso in self.procesos.values():
            if proceso.poll() is None:
                proceso.kill()
                proceso.wait(5)
        for proceso in self.procesos.values():
            proceso.stderr.close()
        for servidor in self.servidores:
            servidor.shutdown()
            servidor.server_close()


ESPERA = 6.0
VENTANA = 3.0


class ApagarServicios(unittest.TestCase):
    def _marcha(self):
        pila = Pila()
        self.addCleanup(pila.cerrar)
        pila.esperar_lista()
        pila.iniciar()
        pila.esperar_marcha()
        return pila

    def test_con_todo_encendido_el_carro_sigue_buscando(self):
        pila = self._marcha()
        time.sleep(ESPERA)
        movimientos = pila.carro.movimientos_desde(time.monotonic() - VENTANA)
        self.assertTrue(movimientos, "sin apagar nada el carro debe seguir explorando")

    def _apagar_y_comprobar(self, nombre):
        pila = self._marcha()
        apagado = time.monotonic()
        pila.apagar(nombre)
        time.sleep(ESPERA + VENTANA)
        movimientos = pila.carro.movimientos_desde(apagado + ESPERA)
        self.assertEqual(movimientos, [], nombre + " apagado: el carro recibio " + str(movimientos))
        self.assertFalse(pila.carro.moviendo(), nombre + " apagado: el carro sigue en marcha")


def _caso(nombre):
    def prueba(self):
        self._apagar_y_comprobar(nombre)
    prueba.__name__ = "test_apagar_" + nombre
    return prueba


for _nombre in ("orquestador", "robot", "monitor", "bitacora", "catalogo", "vla", "llm", "vlm", "gateway"):
    if _nombre == "gateway" and not HAY_GATEWAY:
        continue
    setattr(ApagarServicios, "test_apagar_" + _nombre, _caso(_nombre))


if __name__ == "__main__":
    unittest.main(verbosity=2)
