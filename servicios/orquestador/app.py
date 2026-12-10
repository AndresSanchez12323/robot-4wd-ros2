"""Orquestador: la saga de la mision. No habla con el carro ni guarda nada propio.

Cada paso llama a otro microservicio. Si uno no contesta, la compensacion es parar el carro.
Mientras dura la mision corren dos hilos:
  - permiso: renueva cada 0,4 s el permiso del servicio robot (si este proceso muere, vence).
  - vigilante: pregunta al monitor cada segundo; dos revisiones malas seguidas paran el carro.

El mando manual (control de PS4 en la pagina) es la otra saga: usa el mismo permiso y el
mismo vigilante, y ademas se suelta solo si el mando deja de mandar ordenes por 0,6 s.

Camara en vivo: fuera de una mision y fuera del mando, un hilo toma fotos y el VLM marca
con cajas lo que ve (CAMARA_VIVA=0 lo apaga). Con el mando no mira: el stick tiene el enlace.
"""

import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from comun.servicio import Base, al_apagar, leer_json, pedir, responder, servir, token_valido
from orquestador.logica import (ACCIONES, Vigia, confirmaciones, confirmar_con_vlm, esperar_otra_foto,
                                fusionar, llegada, seguir_busqueda, topes_orden,
                                 velocidades_mando)

TOKEN = os.environ.get("TOKEN", "")
URLS = {nombre: os.environ.get(nombre.upper() + "_URL", "").rstrip("/")
        for nombre in ("llm", "vlm", "vla", "robot", "catalogo", "bitacora", "monitor")}
# Detector rapido (YOLO-World). Opcional: sin el, todo se mira con el VLM, como antes.
DETECTOR_URL = os.environ.get("DETECTOR_URL", "").rstrip("/")
PUERTO = int(os.environ.get("PUERTO", "8080"))
PASOS = int(os.environ.get("PASOS_POR_LUGAR", "40"))
GIRO_SEGUNDOS = 0.35
AVANCE_SEGUNDOS = 0.8
ACERCAR_SEGUNDOS = 1.2
MANDO_SILENCIO = 0.6
CAMARA_VIVA = os.environ.get("CAMARA_VIVA", "1") == "1"
CAMARA_PAUSA = float(os.environ.get("CAMARA_PAUSA", "0.05"))


class Caido(Exception):
    """Un microservicio no contesto o contesto mal."""


candado = threading.Lock()
en_curso = threading.Event()
detener = threading.Event()
motivo = {"texto": ""}
mando = {"fin": None, "ultimo": 0.0}
mando_vel = {"izq": 0, "der": 0, "nueva": False, "fallos": 0}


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
        "fuente": decision.get("fuente") or "", "modelo": vision.get("fuente_vision") or "",
        "accion": decision.get("accion") or "", "motivo": decision.get("motivo") or "",
    }, timeout=4)


def _detectar(objetivo, foto, pistas=None):
    """Detector rapido. None si no hay detector o no contesto (entonces mira el VLM)."""
    if not DETECTOR_URL:
        return None
    codigo, datos = pedir(DETECTOR_URL + "/detectar", {"objetivo": objetivo, "imagen": foto, "pistas": pistas or []},
                          token=TOKEN, timeout=5, limite=200_000)
    return datos if codigo == 200 and isinstance(datos, dict) and datos.get("sano") else None


def _vlm(nombre, foto, pistas):
    vision = _llamar("vlm", "/ver", {"objeto": nombre, "imagen": foto, "pistas": pistas}, timeout=80)
    if not vision.get("sano"):
        raise Caido("vlm")
    vision["fuente_vision"] = "vlm"
    return vision


def _mirar(nombre, pistas, consultar_vlm=True):
    """El Victus saca la foto, la achica y YOLO busca. Si YOLO cree ver el objetivo, el
    modelo grande mira esa misma foto y solo su confirmacion fija la meta. Si YOLO no
    ve nada, el modelo grande entra solo cada varios pasos."""
    paquete = _llamar("robot", "/mirar", {"objetivo": nombre, "pistas": pistas}, timeout=8)
    foto = paquete.get("imagen")
    if not isinstance(foto, str) or not foto:
        raise Caido("robot")
    vision = paquete.get("vision") if isinstance(paquete.get("vision"), dict) else None
    if vision is None:
        vision = _detectar(nombre, foto, pistas)
        if vision is not None:
            vision["fuente_vision"] = "detector"
    if confirmar_con_vlm(vision, consultar_vlm):
        yolo = vision
        vision = fusionar(yolo, _vlm(nombre, foto, pistas))
    elif vision is not None and not vision.get("fuente_vision"):
        vision["fuente_vision"] = "detector"
    vision["objeto"] = _llamar("catalogo", "/reconocer",
                               {"destino": nombre, "visto": vision.get("objeto")}).get("objeto")
    lidar = paquete.get("lidar") if isinstance(paquete.get("lidar"), dict) else None
    if lidar is None:
        _estado_actual, lidar = _estado()
    return foto, vision, lidar


def _mision_propia():
    """Hay una mision (no el mando manual): ella toma y publica sus propias fotos."""
    return en_curso.is_set() and not _mando_activo()


def _camara_ocupada():
    """Mision o mando: nadie mas pide fotos. Con el stick el enlace es solo para las ruedas."""
    return _mision_propia() or _mando_activo()


def _camara_viva():
    """Sin mision y sin mando, la camara sigue mirando: foto -> VLM -> cajas en el panel.
    Solo lee; nunca mueve el carro ni toca su permiso."""
    pausa = CAMARA_PAUSA
    while True:
        time.sleep(pausa)
        if _camara_ocupada():
            pausa = 0.2
            continue
        try:
            paquete = _llamar("robot", "/mirar", {"objetivo": "", "pistas": []}, timeout=8)
            if _camara_ocupada():
                continue
            foto = paquete.get("imagen")
            vision = paquete.get("vision") if isinstance(paquete.get("vision"), dict) else None
            if vision is None and isinstance(foto, str):
                vision = _detectar("", foto) or _llamar("vlm", "/ver", {"objeto": "", "imagen": foto}, timeout=40)
            if not isinstance(vision, dict):
                continue
            lidar = paquete.get("lidar") if isinstance(paquete.get("lidar"), dict) else None
            if lidar is None:
                _estado_actual, lidar = _estado()
            if _camara_ocupada():
                continue
            _percepcion("", foto, vision, lidar, {"accion": "en vivo", "fuente": "camara",
                                                  "motivo": "Camara en vivo: detecta sin moverse"})
            pausa = CAMARA_PAUSA
        except Caido:
            pausa = 3.0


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
    espera = 1.0
    while not fin.wait(espera):
        caidos = vigia.anotar(_revision())
        if caidos:
            _cortar("Se apago: " + ", ".join(caidos))
            return
        # Tras una revision mala se confirma enseguida: no se esperan dos segundos completos.
        espera = 1.0 if vigia.fallos == 0 else 0.2


def _estado():
    datos = _llamar("robot", "/estado")
    estado, lidar = datos.get("estado"), datos.get("lidar")
    if not isinstance(estado, dict) or not isinstance(lidar, dict):
        raise Caido("robot")
    return estado, lidar


def _esperar_orden(limite):
    """El carro corta solo la orden con topes: se espera a que termine en vez de pararlo antes."""
    fin = time.monotonic() + limite + 0.5
    detener.wait(0.35)
    while not detener.is_set() and time.monotonic() < fin:
        try:
            estado, _lidar = _estado()
        except Caido:
            return
        if not estado.get("activa"):
            return
        detener.wait(0.12)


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


def _mando_activo():
    with candado:
        return mando["fin"] is not None


def _soltar_mando(fin, texto):
    with candado:
        if mando["fin"] is not fin:
            return
        mando["fin"] = None
        en_curso.clear()
    fin.set()
    try:
        _llamar("robot", "/soltar", {})
    except Caido:
        _parar_robot()
    _publicar_seguro(estado="detenida", detalle=texto, accion="parar")


def _empujar_mando(fin):
    """Manda al carro la ultima velocidad, sin encolar las anteriores. La pagina no espera
    el viaje hasta el S3: este hilo lo hace y, si el stick cambio mientras tanto, manda la nueva."""
    ultimo_envio = 0.0
    while not fin.is_set():
        ahora = time.monotonic()
        with candado:
            if mando["fin"] is not fin:
                return
            nueva = mando_vel["nueva"]
            izq, der = mando_vel["izq"], mando_vel["der"]
            # Sin un valor del stick todavia no se manda un 0 que encolaria el enlace.
            repetir = ultimo_envio > 0 and ahora - ultimo_envio >= 0.2
            if nueva or repetir:
                mando_vel["nueva"] = False
                nueva = True
        if not nueva:
            fin.wait(0.02)
            continue
        try:
            _llamar("robot", "/orden", {"accion": "manual", "izq": izq, "der": der}, timeout=1.2)
        except Caido:
            with candado:
                mando_vel["fallos"] += 1
                mando_vel["nueva"] = True
            fin.wait(0.05)
        else:
            ultimo_envio = time.monotonic()
            with candado:
                mando_vel["fallos"] = 0


def _cuidar_mando(fin):
    """Suelta el mando si deja de llegar ordenes o si algo pidio parar."""
    while not fin.wait(0.1):
        with candado:
            silencio = time.monotonic() - mando["ultimo"]
        if detener.is_set():
            _soltar_mando(fin, "Mando detenido: " + (motivo["texto"] or "parada"))
            return
        if silencio > MANDO_SILENCIO:
            _soltar_mando(fin, "Mando sin senal; el carro quedo quieto")
            return


def _empezar_mando():
    """Toma el carro para el mando. Devuelve el evento fin o lanza Caido / ValueError."""
    with candado:
        if en_curso.is_set():
            raise ValueError("hay una mision en curso")
        en_curso.set()
    try:
        revision = _revision()
        if not revision or not revision.get("listo"):
            faltan = revision.get("faltan") if revision else ["monitor"]
            raise Caido("faltan " + ", ".join(map(str, faltan)))
        _llamar("robot", "/permiso", {}, timeout=1.5)
    except Caido:
        en_curso.clear()
        raise
    detener.clear()
    motivo["texto"] = ""
    fin = threading.Event()
    with candado:
        mando["fin"] = fin
        mando["ultimo"] = time.monotonic()
        mando_vel.update(izq=0, der=0, nueva=False, fallos=0)
    threading.Thread(target=_empujar_mando, args=(fin,), daemon=True).start()
    threading.Thread(target=_renovar_permiso, args=(fin,), daemon=True).start()
    threading.Thread(target=_vigilar, args=(fin,), daemon=True).start()
    threading.Thread(target=_cuidar_mando, args=(fin,), daemon=True).start()
    _publicar_seguro(estado="manual", detalle="Mando manual (PS4)", lugar="", accion="manual")
    return fin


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
    if len(lugares) == len(nombres):
        for ident, nombre in zip(lugares, nombres):
            if ident == 0 and isinstance(nombre, str):
                try:
                    _llamar("catalogo", "/anotar", {"destino": nombre})
                except Caido:
                    pass

    estado, _lidar = _estado()
    entorno = None   # mapa de lo visto: sirve para los siguientes objetivos de la misma mision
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
        memoria = {"entorno": entorno} if entorno else None
        seguidas = 0
        caja_previa = None
        meta_fija = False
        giro_hecho = 0.0
        llegada_previa = False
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
            # El servicio robot, junto al carro, espera a que pare y lo dice en "quieto".
            # Solo si no lo logro se vuelve a preguntar el estado cruzando a AWS.
            parada = _llamar("robot", "/orden", {"accion": "parar"}, timeout=6)
            if parada.get("quieto"):
                detener.wait(0.15)
            elif not _esperar_quieto():
                _parar_robot()
                _publicar(estado="detenida", detalle="El carro no quedo quieto para la foto")
                return
            if detener.is_set():
                break
            # Cada foto pasa por el modelo fuerte. Una deteccion nueva no fija la meta
            # hasta repetirse, con la caja en un rumbo parecido. La memoria si se ejecuta.
            foto, vision, lidar = _mirar(nombre, pistas, consultar_vlm=True)
            seguidas, caja_previa = confirmaciones(
                caja_previa, seguidas, bool(vision.get("visible")), vision.get("caja"), giro=giro_hecho)
            giro_hecho = 0.0
            memoria_antes = memoria
            decision = _llamar("vla", "/decidir", {"destino": nombre, "vision": vision, "lidar": lidar,
                                                   "memoria": memoria}, timeout=4)
            if decision.get("accion") not in ACCIONES:
                raise Caido("vla")
            memoria = decision.get("memoria")
            if isinstance(memoria, dict) and isinstance(memoria.get("entorno"), dict):
                entorno = memoria["entorno"]
            _percepcion(nombre, foto, vision, lidar, decision)
            if detener.is_set():
                break
            if decision["accion"] == "parar":
                _parar_robot()
                if decision.get("llegada_confirmada") is not True:
                    _publicar(estado="detenida", accion="parar", detalle=decision.get("motivo", "Llegada sin confirmar"))
                    return
                if llegada_previa and seguidas >= 2:
                    _publicar(accion="parar", detalle=decision["motivo"])
                    break
                llegada_previa = True
                _publicar(accion="parar", detalle="Verificando llegada a " + nombre)
                continue
            llegada_previa = False
            if esperar_otra_foto(decision["accion"], decision.get("fuente"), seguidas, meta_fija):
                if isinstance(memoria, dict) and isinstance(memoria_antes, dict):
                    entorno_nuevo = memoria.get("entorno")
                    entorno_viejo = memoria_antes.get("entorno")
                    if isinstance(entorno_nuevo, dict) and isinstance(entorno_viejo, dict):
                        entorno_nuevo["pose"] = entorno_viejo.get("pose")
                        entorno = entorno_nuevo
                _publicar(accion="parar", detalle="Otra foto antes de fijar " + nombre)
                continue
            if str(decision.get("fuente") or "").startswith("camara") and (
                    seguidas >= 2 or str(decision.get("accion") or "").startswith("girar")):
                meta_fija = True
            visto = decision["accion"] == "avanzar"
            accion, sentido, pasos_sin_ver = seguir_busqueda(
                decision["accion"], sentido, bool(lidar.get("frente_libre")), pasos_sin_ver)
            _publicar(accion=accion, detalle=decision.get("motivo", nombre))
            if detener.is_set():
                _parar_robot()
                break
            orden = {"accion": accion}
            if accion == decision.get("accion"):
                orden.update(topes_orden(accion, decision))
            _llamar("robot", "/orden", orden)
            ultima = accion
            ordenes += 1
            confirmado = bool(visto and accion == "avanzar")
            giro_hecho = float(decision["rumbo"]) if accion.startswith("girar_") and isinstance(
                decision.get("rumbo"), (int, float)) else 0.0
            if "ms" in orden:
                _esperar_orden(orden["ms"] / 1000.0)
            elif accion.startswith("girar_"):
                segundos = decision.get("segundos")
                # Hacia el objetivo el tiempo es el del angulo: un minimo de 0,15 s se pasa de largo.
                piso = 0.08 if str(decision.get("fuente", "")).startswith(("camara", "memoria", "mapa", "lidar+")) else 0.15
                detener.wait(min(0.8, max(piso, segundos)) if isinstance(segundos, (int, float)) else GIRO_SEGUNDOS)
            elif accion == "retroceder":
                segundos = decision.get("segundos")
                detener.wait(min(0.8, max(0.3, segundos)) if isinstance(segundos, (int, float)) else 0.4)
            elif accion == "avanzar" and isinstance(decision.get("segundos"), (int, float)):
                detener.wait(min(ACERCAR_SEGUNDOS, max(0.2, decision["segundos"])))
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
                                  "detalle": "mando manual" if _mando_activo() else
                                  "mision en curso" if en_curso.is_set() else "esperando"})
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
        if ruta == "/api/manual":
            self._manual()
            return
        if ruta == "/api/manual/soltar":
            with candado:
                fin = mando["fin"]
            if fin is not None:
                _soltar_mando(fin, "Mando soltado por el operador")
            responder(self, 200, {"sano": True, "detalle": "mando suelto"})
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


    def _manual(self):
        try:
            izq, der = velocidades_mando(leer_json(self, 500))
        except ValueError:
            self.rechazar(400, "velocidad")
            return
        with candado:
            fin = mando["fin"]
        if fin is None:
            try:
                fin = _empezar_mando()
            except ValueError as exc:
                self.rechazar(409, str(exc))
                return
            except Caido as caido:
                self.rechazar(503, "No se puede manejar: " + str(caido))
                return
        if detener.is_set():
            self.rechazar(409, "mando detenido")
            return
        with candado:
            mando["ultimo"] = time.monotonic()
            mando_vel.update(izq=izq, der=der, nueva=True)
            fallos = mando_vel["fallos"]
        if fallos >= 3:
            self.rechazar(503, "el carro no acepto la orden")
            return
        responder(self, 200, {"sano": True, "izq": izq, "der": der})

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
    if CAMARA_VIVA:
        threading.Thread(target=_camara_viva, daemon=True).start()
    servir(Orquestador, PUERTO)
