"""Servicio robot. Es el unico que habla con el ESP32-S3.

El firmware cuenta cualquier GET /estado como latido del operador. Por eso este servicio
no mueve el carro sin un permiso vigente del orquestador: cuando el permiso vence, manda
parar. Si este servicio se apaga, nadie consulta /estado y el firmware para en 1,2 s.
"""

import base64
import json
import os
import sys
import threading
import time
from urllib.request import Request, urlopen

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from comun.servicio import Base, al_apagar, leer_json, pedir, responder, servir, token_valido
from robot.logica import (ACCIONES, Permiso, achicar_jpeg, captura_valida, consulta_mision, en_marcha,
                          mando_disponible, resumen_lidar, robot_util, velocidades)

TOKEN = os.environ.get("TOKEN", "")
CARRO_URL = os.environ.get("CARRO_URL", "").rstrip("/")
DETECTOR_URL = os.environ.get("DETECTOR_URL", "").rstrip("/")
PUERTO = int(os.environ.get("PUERTO", "8080"))
PERMISO_SEGUNDOS = float(os.environ.get("PERMISO_SEGUNDOS", "1.5"))
CADENCIA = 0.4
# Mando PS4: la nube puede tardar mas que los 400 ms que el S3 espera entre ordenes manuales.
# Este servicio (en el Victus, junto al carro) repite la ultima orden cada 150 ms, pero solo
# mientras sigan llegando ordenes nuevas (0,7 s) y el permiso del orquestador este vigente.
REPETIR = 0.15
MANDO_VIGENTE = 0.7

permiso = Permiso(PERMISO_SEGUNDOS)
candado = threading.Lock()
enlace = threading.Lock()
ultimo = {"estado": None, "hora": 0.0}
mando = {"izq": 0, "der": 0, "hora": None}


def _mando_en_uso():
    with candado:
        hora = mando["hora"]
    return hora is not None and time.monotonic() - hora <= MANDO_VIGENTE


def _anotar_estado(estado, conservar=False):
    if not isinstance(estado, dict):
        if conservar:
            return _reciente(edad=2)
        estado = None
    with candado:
        ultimo["estado"] = estado
        ultimo["hora"] = time.monotonic()
    return estado


def _pedir_estado(timeout):
    try:
        with urlopen(CARRO_URL + "/estado", timeout=timeout) as respuesta:
            return json.loads(respuesta.read(200_000).decode())
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def _leer_carro(timeout=1.5):
    # El S3 atiende de a una peticion. Si el latido y la foto salen juntos, una espera o falla.
    with enlace:
        return _anotar_estado(_pedir_estado(timeout))


def _reciente(edad=1.5):
    with candado:
        if ultimo["estado"] is not None and time.monotonic() - ultimo["hora"] < edad:
            return ultimo["estado"]
    return None


def _mandar(accion, datos=None):
    solicitud = Request(CARRO_URL + "/mision?" + consulta_mision(accion, datos), data=b"", method="POST", headers={"X-Robot": "1"})
    with enlace:
        with urlopen(solicitud, timeout=2) as respuesta:
            respuesta.read(200)


def _mandar_manual(izq, der):
    solicitud = Request("%s/manual?izq=%d&der=%d" % (CARRO_URL, izq, der), data=b"", method="POST",
                        headers={"X-Robot": "1"})
    with enlace:
        with urlopen(solicitud, timeout=1) as respuesta:
            respuesta.read(200)


def _olvidar_mando():
    with candado:
        mando["hora"] = None


def _repetidor():
    while True:
        time.sleep(REPETIR)
        with candado:
            hora, izq, der = mando["hora"], mando["izq"], mando["der"]
        if hora is None:
            continue
        if time.monotonic() - hora > MANDO_VIGENTE or not permiso.vigente():
            _olvidar_mando()
            _parar()
            continue
        try:
            _mandar_manual(izq, der)
        except (OSError, ValueError):
            pass


def _parar():
    try:
        _mandar("parar")
        return True
    except (OSError, ValueError):
        return False


def _guardia():
    """Mantiene fresco el estado y para el carro si se mueve sin permiso.
    Con el mando no espera al estado: si el enlace esta libre lo refresca, si no, lo deja al stick."""
    while True:
        if _mando_en_uso():
            if enlace.acquire(blocking=False):
                try:
                    estado = _anotar_estado(_pedir_estado(0.2), conservar=True)
                finally:
                    enlace.release()
            else:
                estado = _reciente(edad=2)
            if not permiso.vigente() or permiso.recien_vencido():
                _olvidar_mando()
                _parar()
            time.sleep(0.2)
            continue
        estado = _leer_carro()
        if permiso.recien_vencido() or (not permiso.vigente() and en_marcha(estado)):
            _parar()
        time.sleep(CADENCIA)


def _hasta_quieto(limite=2.0):
    """Espera aqui, junto al carro, a que las ruedas paren. Evita preguntar el estado a AWS varias veces."""
    fin = time.monotonic() + limite
    while True:
        estado = _leer_carro(timeout=1.2)
        if isinstance(estado, dict) and not estado.get("activa") and not estado.get("moviendo"):
            return True
        if time.monotonic() >= fin:
            return False
        time.sleep(0.08)


def _captura():
    with enlace:
        with urlopen(CARRO_URL + "/captura", timeout=5) as respuesta:
            bruto = respuesta.read(1_300_000)
            tipo = respuesta.headers.get_content_type()
    if not captura_valida(tipo, bruto):
        raise ValueError("captura")
    return base64.b64encode(achicar_jpeg(bruto)).decode("ascii")


def _vision_local(imagen, objetivo, pistas):
    """YOLO en este equipo. None si no esta: el orquestador usa el modelo grande."""
    if not DETECTOR_URL:
        return None
    codigo, datos = pedir(DETECTOR_URL + "/detectar",
                          {"objetivo": objetivo, "imagen": imagen, "pistas": pistas},
                          token=TOKEN, timeout=4, limite=200_000)
    if codigo == 200 and isinstance(datos, dict) and datos.get("sano"):
        datos["fuente_vision"] = "detector"
        return datos
    return None


class Robot(Base):
    def do_GET(self):
        ruta = self.ruta()
        if ruta == "/salud":
            estado = _reciente()
            sano = robot_util(estado)
            responder(self, 200 if sano else 503, {
                "servicio": "robot", "sano": sano,
                "detalle": "carro listo" if sano else "carro sin permiso o sin enlace",
            })
            return
        if not token_valido(self, TOKEN):
            self.rechazar(401, "token")
            return
        if ruta == "/telemetria":
            estado = _reciente()
            if estado is None:
                responder(self, 200, {"conectado": False})
                return
            responder(self, 200, {"conectado": True, "listo": robot_util(estado), "permiso_mision": permiso.vigente(),
                                  "mando": mando_disponible(estado),
                                  "estado": {k: v for k, v in estado.items() if k != "mapa"},
                                  "lidar": resumen_lidar(estado)})
            return
        if ruta == "/estado":
            estado = _reciente(edad=2) if _mando_en_uso() else None
            if estado is None:
                estado = _leer_carro()
            if estado is None:
                self.rechazar(503, "carro sin enlace")
                return
            responder(self, 200, {"sano": robot_util(estado), "estado": estado, "lidar": resumen_lidar(estado)})
            return
        if ruta == "/captura":
            if _mando_en_uso():
                self.rechazar(503, "mando en uso")
                return
            try:
                imagen = _captura()
            except (OSError, ValueError):
                self.rechazar(503, "sin captura")
                return
            responder(self, 200, {"sano": True, "imagen": imagen})
            return
        self.rechazar(404, "ruta")

    def do_POST(self):
        ruta = self.ruta()
        if not token_valido(self, TOKEN):
            self.rechazar(401, "token")
            return
        if ruta == "/mirar":
            if _mando_en_uso():
                self.rechazar(503, "mando en uso")
                return
            try:
                datos = leer_json(self, 4_000)
            except ValueError as exc:
                self.rechazar(400, str(exc))
                return
            objetivo = datos.get("objetivo") or ""
            pistas = datos.get("pistas") if isinstance(datos.get("pistas"), list) else []
            if not isinstance(objetivo, str) or len(objetivo) > 40:
                self.rechazar(400, "objetivo")
                return
            try:
                imagen = _captura()
            except (OSError, ValueError):
                self.rechazar(503, "sin captura")
                return
            estado = _leer_carro()
            responder(self, 200, {
                "sano": True, "imagen": imagen, "vision": _vision_local(imagen, objetivo.strip(), pistas),
                "estado": estado, "lidar": resumen_lidar(estado) if isinstance(estado, dict) else None,
            })
            return
        if ruta == "/permiso":
            permiso.renovar()
            responder(self, 200, {"sano": True, "segundos": PERMISO_SEGUNDOS})
            return
        if ruta == "/soltar":
            _olvidar_mando()
            permiso.soltar()
            responder(self, 200 if _parar() else 503, {"sano": True, "detalle": "permiso suelto"})
            return
        if ruta != "/orden":
            self.rechazar(404, "ruta")
            return
        try:
            datos = leer_json(self, 1_000)
            accion = datos.get("accion")
        except ValueError as exc:
            self.rechazar(400, str(exc))
            return
        if accion not in ACCIONES:
            self.rechazar(400, "accion")
            return
        if accion == "parar":
            _olvidar_mando()
            bien = _parar()
            responder(self, 200 if bien else 503, {"sano": bien, "detalle": "STOP", "quieto": _hasta_quieto() if bien else False})
            return
        if not permiso.vigente():
            self.rechazar(409, "sin permiso del orquestador")
            return
        if accion == "manual":
            try:
                izq, der = velocidades(datos)
            except ValueError:
                self.rechazar(400, "velocidad")
                return
            if not mando_disponible(_reciente()):
                self.rechazar(409, "el firmware del S3 no tiene mando (flashear 1.7)")
                return
            try:
                _mandar_manual(izq, der)
            except (OSError, ValueError):
                self.rechazar(503, "el carro rechazo la orden manual")
                return
            with candado:
                mando.update(izq=izq, der=der, hora=time.monotonic())
            responder(self, 200, {"sano": True, "detalle": "manual", "izq": izq, "der": der})
            return
        _olvidar_mando()
        try:
            _mandar(accion, datos)
        except (OSError, ValueError):
            self.rechazar(503, "el carro rechazo la orden")
            return
        responder(self, 200, {"sano": True, "detalle": accion})


if __name__ == "__main__":
    if not TOKEN or not CARRO_URL:
        raise SystemExit("Falta TOKEN o CARRO_URL")
    al_apagar(_parar)
    threading.Thread(target=_guardia, daemon=True).start()
    threading.Thread(target=_repetidor, daemon=True).start()
    servir(Robot, PUERTO)
