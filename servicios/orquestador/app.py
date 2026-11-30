"""Orquestador: la saga de la mision. No habla con el carro ni guarda nada propio.

Cada paso llama a otro microservicio. Si uno no contesta, la compensacion es parar el carro.
Mientras dura la mision corren dos hilos:
  - permiso: renueva cada 0,4 s el permiso del servicio robot (si este proceso muere, vence).
  - vigilante: pregunta al monitor cada segundo; dos revisiones malas seguidas paran el carro.
"""

import os
import sys
import threading

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from comun.servicio import Base, al_apagar, leer_json, pedir, responder, servir, token_valido
from orquestador.logica import ACCIONES, Vigia, llegada, seguir_busqueda

TOKEN = os.environ.get("TOKEN", "")
URLS = {nombre: os.environ.get(nombre.upper() + "_URL", "").rstrip("/")
        for nombre in ("llm", "vlm", "vla", "robot", "catalogo", "bitacora", "monitor")}
PUERTO = int(os.environ.get("PUERTO", "8080"))
PASOS = int(os.environ.get("PASOS_POR_LUGAR", "40"))
GIRO_SEGUNDOS = 0.35
AVANCE_SEGUNDOS = 0.8
ACERCAR_SEGUNDOS = 1.2


class Caido(Exception):
    """Un microservicio no contesto o contesto mal."""


candado = threading.Lock()
en_curso = threading.Event()
detener = threading.Event()
motivo = {"texto": ""}


def viene_del_gateway(handler):
    return handler.headers.get("X-Entrada") == "graphql"


def _llamar(nombre, ruta, cuerpo=None, timeout=2.5):
    codigo, datos = pedir(URLS[nombre] + ruta, cuerpo, token=TOKEN, timeout=timeout, limite=2_100_000)
    if codigo != 200 or not isinstance(datos, dict):
        raise Caido(nombre)
    return datos


def _parar_robot():
    try:
        _llamar("robot", "/orden", {"accion": "parar"})
    except Caido:
        return


def _cortar(texto):
    """Primera causa que pide parar: queda anotada y el carro se detiene ya."""
    with candado:
        if not detener.is_set():
            motivo["texto"] = texto
            detener.set()
    _parar_robot()


def _publicar(**cambios):
    _llamar("bitacora", "/publicar", cambios)


def _percepcion(objetivo, foto, vision, lidar, decision=None):
    """Lo que vio y sintio en este paso, para la interfaz. Si la bitacora no anota, se para."""
    decision = decision or {}
    _llamar("bitacora", "/percepcion", {
        "objetivo": objetivo, "imagen": foto,
        "objetos": vision.get("objetos") or [], "caja": vision.get("caja"),
        "celdas": lidar.get("celdas") or [], "radio": lidar.get("radio"),
        "rumbo": decision.get("rumbo"), "distancia": decision.get("distancia") or 0,
        "fuente": decision.get("fuente") or "", "accion": decision.get("accion") or "",
        "motivo": decision.get("motivo") or "",
    }, timeout=4)


def _mirar(nombre, pistas):
    """Foto -> VLM -> nombre del catalogo. No mueve el carro."""
    _estado_actual, lidar = _estado()
    foto = _llamar("robot", "/captura", timeout=6).get("imagen")
    vision = _llamar("vlm", "/ver", {"objeto": nombre, "imagen": foto, "pistas": pistas}, timeout=80)
    if not vision.get("sano"):
        raise Caido("vlm")
    vision["objeto"] = _llamar("catalogo", "/reconocer",
                               {"destino": nombre, "visto": vision.get("objeto")}).get("objeto")
    return foto, vision, lidar


def _publicar_seguro(**cambios):
    try:
        _publicar(**cambios)
    except Caido:
        return


def _revision():
    codigo, datos = pedir(URLS["monitor"] + "/salud", timeout=4, limite=20_000)
    return datos if codigo in (200, 503) and isinstance(datos, dict) else None


def _renovar_permiso(fin):
    fallos = 0
    while not fin.wait(0.4):
        try:
            _llamar("robot", "/permiso", {}, timeout=1)
            fallos = 0
        except Caido:
            fallos += 1
            if fallos >= 2:
                _cortar("Se apago: robot")
                return


def _vigilar(fin):
    vigia = Vigia()
    while not fin.wait(1.0):
        caidos = vigia.anotar(_revision())
        if caidos:
            _cortar("Se apago: " + ", ".join(caidos))
            return


def _estado():
    datos = _llamar("robot", "/estado")
    estado, lidar = datos.get("estado"), datos.get("lidar")
    if not isinstance(estado, dict) or not isinstance(lidar, dict):
        raise Caido("robot")
    return estado, lidar


def _esperar_quieto():
    for _intento in range(20):
        if detener.is_set():
            return True
        estado, _lidar = _estado()
        if not estado.get("activa") and not estado.get("moviendo"):
            detener.wait(0.15)
            return True
        detener.wait(0.1)
    return False


def _ciclo(texto):
    detener.clear()
    motivo["texto"] = ""
    fin = threading.Event()
    try:
        _recorrer(texto, fin)
    except Caido as caido:
        _cortar("No respondio: " + str(caido))
        _publicar_seguro(estado="detenida", detalle=motivo["texto"] + ". El carro quedo quieto.", accion="parar")
    except Exception:
        _cortar("Error interno del orquestador")
        _publicar_seguro(estado="detenida", detalle="La mision se interrumpio y el carro quedo quieto", accion="parar")
    finally:
        fin.set()
        try:
            _llamar("robot", "/soltar", {})
        except Caido:
            pass
        en_curso.clear()


def _recorrer(texto, fin):
    _llamar("bitacora", "/reiniciar", {})
    _publicar(estado="revisando", detalle="Frase: " + texto[:200], lugares=[], nombres=[], lugar="", accion="")
    revision = _revision()
    if not revision or not revision.get("listo"):
        faltan = revision.get("faltan") if revision else ["monitor"]
        _publicar(estado="rechazada", detalle="Faltan servicios: " + ", ".join(map(str, faltan)))
        return
    catalogo = _llamar("catalogo", "/catalogo").get("catalogo")
    _llamar("robot", "/permiso", {})
    threading.Thread(target=_renovar_permiso, args=(fin,), daemon=True).start()
    threading.Thread(target=_vigilar, args=(fin,), daemon=True).start()

    try:
        interpretacion = _llamar("llm", "/interpretar", {"texto": texto, "catalogo": catalogo}, timeout=70)
    except Caido:
        interpretacion = None
    lugares = (interpretacion or {}).get("lugares")
    nombres = (interpretacion or {}).get("nombres")
    if not isinstance(lugares, list) or not lugares or not isinstance(nombres, list):
        _parar_robot()
        _publicar(estado="rechazada", detalle="El LLM no devolvio lugares. El carro sigue quieto.")
        return
    _publicar(lugares=lugares, nombres=nombres, estado="en_marcha")

    estado, _lidar = _estado()
    for nombre in nombres:
        if detener.is_set():
            break
        _publicar(lugar=nombre, detalle="Buscando " + nombre)
        pistas = _llamar("catalogo", "/pistas", {"destino": nombre}).get("pistas") or []
        parada_inicial = estado.get("ultimaParada")
        ultima = ""
        ordenes = 0
        sentido = 1
        pasos_sin_ver = 0
        confirmado = False
        memoria = None
        for _paso in range(PASOS):
            if detener.is_set():
                break
            estado, _lidar = _estado()
            if ordenes >= 1:
                resultado = llegada(ultima or "explorar", estado, parada_inicial, ordenes, confirmado)
                if resultado == "llegue":
                    _parar_robot()
                    break
                if resultado == "fallo":
                    _parar_robot()
                    _publicar(estado="detenida", detalle="El carro paro por " + str(estado.get("ultimaParada")))
                    return
            _publicar(accion="parar", detalle="Quieto para mirar " + nombre)
            _llamar("robot", "/orden", {"accion": "parar"})
            if not _esperar_quieto():
                _parar_robot()
                _publicar(estado="detenida", detalle="El carro no quedo quieto para la foto")
                return
            if detener.is_set():
                break
            foto, vision, lidar = _mirar(nombre, pistas)
            decision = _llamar("vla", "/decidir", {"destino": nombre, "vision": vision, "lidar": lidar,
                                                   "memoria": memoria}, timeout=4)
            if decision.get("accion") not in ACCIONES:
                raise Caido("vla")
            memoria = decision.get("memoria")
            _percepcion(nombre, foto, vision, lidar, decision)
            visto = decision["accion"] == "avanzar"
            accion, sentido, pasos_sin_ver = seguir_busqueda(
                decision["accion"], sentido, bool(lidar.get("frente_libre")), pasos_sin_ver)
            _publicar(accion=accion, detalle=decision.get("motivo", nombre))
            if accion == "parar" or detener.is_set():
                _parar_robot()
                break
            _llamar("robot", "/orden", {"accion": accion})
            ultima = accion
            ordenes += 1
            confirmado = bool(visto and accion == "avanzar")
            if accion.startswith("girar_"):
                segundos = decision.get("segundos")
                detener.wait(min(0.8, max(0.15, segundos)) if isinstance(segundos, (int, float)) else GIRO_SEGUNDOS)
            elif visto:
                detener.wait(ACERCAR_SEGUNDOS)
            else:
                detener.wait(AVANCE_SEGUNDOS)
        else:
            _parar_robot()
            _publicar(estado="detenida", detalle="No encontro " + nombre + " a tiempo")
            return
    if detener.is_set():
        _parar_robot()
        _publicar_seguro(estado="detenida", detalle=motivo["texto"] or "Parada pedida por el operador", accion="parar")
        return
    _publicar(estado="completa", detalle="Llego a todos los lugares y quedo detenido", accion="parar")


class Orquestador(Base):
    def do_GET(self):
        if self.ruta() == "/salud":
            responder(self, 200, {"servicio": "orquestador", "sano": True,
                                  "detalle": "mision en curso" if en_curso.is_set() else "esperando"})
            return
        self.rechazar(404, "La entrada es el gateway GraphQL")

    def do_POST(self):
        if not viene_del_gateway(self):
            self.rechazar(403, "usa GraphQL")
            return
        if not token_valido(self, TOKEN):
            self.rechazar(401, "token")
            return
        ruta = self.ruta()
        if ruta == "/api/mirar":
            self._mirar_ahora()
            return
        if ruta == "/api/parar":
            _cortar("Parada pedida por el operador")
            if not en_curso.is_set():
                _publicar_seguro(estado="detenida", detalle="Parada pedida por el operador", accion="parar")
            responder(self, 200, {"sano": True, "detalle": "STOP"})
            return
        if ruta != "/api/mision":
            self.rechazar(404, "ruta")
            return
        try:
            datos = leer_json(self, 8_000)
        except ValueError as exc:
            self.rechazar(400, str(exc))
            return
        texto = datos.get("texto")
        if not isinstance(texto, str) or not texto.strip() or len(texto) > 500:
            self.rechazar(400, "texto")
            return
        with candado:
            if en_curso.is_set():
                self.rechazar(409, "ya hay una mision")
                return
            en_curso.set()
        threading.Thread(target=_ciclo, args=(texto.strip(),), daemon=True).start()
        responder(self, 202, {"sano": True, "detalle": "mision aceptada"})


    def _mirar_ahora(self):
        try:
            objeto = leer_json(self, 2_000).get("objeto")
        except ValueError as exc:
            self.rechazar(400, str(exc))
            return
        if not isinstance(objeto, str) or not 1 <= len(objeto.strip()) <= 40:
            self.rechazar(400, "objeto")
            return
        objeto = objeto.strip().lower()
        if en_curso.is_set():
            self.rechazar(409, "hay una mision en curso")
            return
        try:
            pistas = _llamar("catalogo", "/pistas", {"destino": objeto}).get("pistas") or []
            foto, vision, lidar = _mirar(objeto, pistas)
            decision = _llamar("vla", "/decidir", {"destino": objeto, "vision": vision, "lidar": lidar}, timeout=4)
            decision["accion"] = "solo mirar"
            _percepcion(objeto, foto, vision, lidar, decision)
        except Caido as caido:
            self.rechazar(503, "No respondio: " + str(caido))
            return
        responder(self, 200, {"sano": True, "visible": vision.get("visible"), "motivo": decision.get("motivo")})


if __name__ == "__main__":
    if not TOKEN or not all(URLS.values()):
        raise SystemExit("Faltan TOKEN o las direcciones de los servicios")
    al_apagar(_parar_robot)
    servir(Orquestador, PUERTO)
