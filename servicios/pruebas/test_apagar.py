"""Apaga cada microservicio en plena marcha y comprueba que el carro queda quieto.

Arranca los procesos reales (los mismos app.py e index.js de los contenedores) en este
equipo. El ESP32-S3 y llama.cpp se simulan: el carro falso imita el corte del firmware
cuando pasan 1,2 s sin GET /estado. No usa la red del carro ni mueve motores.

La segunda parte repite todo con la pila de la nube: el robot detras del puente y el agente
del Victus, como en AWS. Tambien prueba el mando PS4 (modo manual).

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
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

RAIZ = Path(__file__).resolve().parents[1]
TOKEN = "token-de-prueba-0123456789"
JPEG = b"\xff\xd8" + b"\x10" * 300 + b"\xff\xd9"
MOVER = ("explorar", "avanzar", "girar_izquierda", "girar_derecha", "retroceder", "manual")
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
                estado = {"version": "1.7", "enlace": 1, "imu": 1, "lidar": 1, "configurada": 1, "permiso": 1,
                          "operador": 1, "activa": activa, "moviendo": activa, "ultimaParada": "Ninguna",
                          "frente": 0, "radio": 150, "horario": 1, "mapa": [2000] * 72}
                self._enviar("application/json", json.dumps(estado).encode())

            def do_POST(self):
                pedido = urlsplit(self.path)
                accion = "manual" if pedido.path == "/manual" else parse_qs(pedido.query).get("accion", [""])[0]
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

    def __init__(self, nube=False):
        self.carro = Carro()
        self.servidores = [_servidor(self.carro.manejador()), _servidor(Modelo)]
        carro_url = "http://127.0.0.1:%d" % self.servidores[0].server_port
        modelo_url = "http://127.0.0.1:%d" % self.servidores[1].server_port
        nombres = ["catalogo", "robot", "bitacora", "vla", "llm", "vlm", "monitor", "orquestador"]
        if HAY_GATEWAY:
            nombres.append("gateway")
        if nube:
            nombres += ["puente", "agente"]
        self.puertos = {nombre: puerto_libre() for nombre in nombres}
        url = {nombre: "http://127.0.0.1:%d" % puerto for nombre, puerto in self.puertos.items()}
        # En la nube nadie habla directo con el robot: todos llaman al puente.
        robot_visto = url["puente"] if nube else url["robot"]
        comun = {"TOKEN": TOKEN, "PYTHONPATH": str(RAIZ), "PYTHONDONTWRITEBYTECODE": "1", "EXIGIR_GPU": "0"}
        extra = {
            "robot": {"CARRO_URL": carro_url},
            "llm": {"MODELO_URL": modelo_url},
            "vlm": {"MODELO_URL": modelo_url},
            "monitor": dict({nombre.upper() + "_URL": direccion for nombre, direccion in url.items()
                             if nombre != "monitor"}, ROBOT_URL=robot_visto),
            "orquestador": dict({clave + "_URL": url[clave.lower()] for clave in
                                 ("LLM", "VLM", "VLA", "CATALOGO", "BITACORA", "MONITOR")}, ROBOT_URL=robot_visto),
            "gateway": {"ORQUESTADOR_URL": url["orquestador"], "MONITOR_URL": url["monitor"],
                        "BITACORA_URL": url["bitacora"], "ROBOT_URL": robot_visto,
                        "CATALOGO_URL": url["catalogo"]},
            "agente": {"PUENTE_URL": url.get("puente", "") + "/puente", "PUENTE_INSEGURO": "1",
                       "ROBOT_LOCAL": url["robot"]},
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
            elif nombre == "agente":
                orden = [sys.executable, "-u", str(RAIZ / "puente" / "agente.py")]
                carpeta = RAIZ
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

    def manejar(self, izq, der):
        """Lo que manda la pagina cada 120 ms con el mando PS4."""
        cuerpo = json.dumps({"izq": izq, "der": der}).encode()
        solicitud = Request(self.url["orquestador"] + "/api/manual", data=cuerpo, method="POST", headers={
            "Content-Type": "application/json", "Authorization": "Bearer " + TOKEN, "X-Entrada": "graphql"})
        try:
            with urlopen(solicitud, timeout=2) as respuesta:
                return respuesta.status
        except URLError as exc:
            return getattr(exc, "code", None)
        except OSError:
            return None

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
    NUBE = False

    def _marcha(self):
        pila = Pila(self.NUBE)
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


class ApagarEnLaNube(ApagarServicios):
    """Como en AWS: el robot vive en el Victus y se llega a el solo por el puente."""
    NUBE = True


class MandoPs4(unittest.TestCase):
    """El mando PS4 maneja el carro; si la pagina deja de mandar o se cae algo, el carro para."""

    def _manejando(self):
        pila = Pila(nube=True)
        self.addCleanup(pila.cerrar)
        pila.esperar_lista()
        self.seguir = threading.Event()
        self.seguir.set()

        def pagina():
            while self.seguir.is_set():
                pila.manejar(120, 90)
                time.sleep(0.12)
        hilo = threading.Thread(target=pagina, daemon=True)
        hilo.start()
        self.addCleanup(self.seguir.clear)
        pila.esperar_marcha()
        return pila

    def _quieto_desde(self, pila, desde):
        time.sleep(ESPERA + VENTANA)
        movimientos = pila.carro.movimientos_desde(desde + ESPERA)
        self.assertEqual(movimientos, [], "el carro recibio " + str(movimientos))
        self.assertFalse(pila.carro.moviendo(), "el carro sigue en marcha")

    def test_el_mando_mueve_el_carro(self):
        pila = self._manejando()
        time.sleep(2)
        self.assertTrue(pila.carro.movimientos_desde(time.monotonic() - 1), "el mando no llega al carro")

    def test_soltar_el_mando_para_el_carro(self):
        pila = self._manejando()
        self.seguir.clear()
        self._quieto_desde(pila, time.monotonic())

    def test_mision_rechazada_mientras_se_maneja(self):
        pila = self._manejando()
        with self.assertRaises(URLError):
            pila.iniciar()


def _caso(nombre):
    def prueba(self):
        self._apagar_y_comprobar(nombre)
    prueba.__name__ = "test_apagar_" + nombre
    return prueba


def _caso_mando(nombre):
    def prueba(self):
        pila = self._manejando()
        apagado = time.monotonic()
        pila.apagar(nombre)
        self._quieto_desde(pila, apagado)
    prueba.__name__ = "test_mando_apagar_" + nombre
    return prueba


for _nombre in ("orquestador", "robot", "monitor", "bitacora", "catalogo", "vla", "llm", "vlm", "gateway"):
    if _nombre == "gateway" and not HAY_GATEWAY:
        continue
    setattr(ApagarServicios, "test_apagar_" + _nombre, _caso(_nombre))
for _nombre in ("puente", "agente"):
    setattr(ApagarEnLaNube, "test_apagar_" + _nombre, _caso(_nombre))
for _nombre in ("orquestador", "puente", "agente", "robot", "monitor"):
    setattr(MandoPs4, "test_mando_apagar_" + _nombre, _caso_mando(_nombre))


if __name__ == "__main__":
    unittest.main(verbosity=2)
