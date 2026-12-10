"""Reglas de la saga: cuando se llego, como seguir buscando y cuando hay que parar."""

ACCIONES = ("explorar", "avanzar", "girar_izquierda", "girar_derecha", "retroceder", "parar")
PWM_MANDO = 140
TOLERANCIA_CAJA = 8.0
GRADOS_POR_SEGUNDO = 110.0   # el mismo del VLA
VLM_SOLO = 0.9               # el modelo grande solo, sin YOLO, necesita esta confianza
ARRANQUE_MS = 500            # los motores tardan ~0,4-0,5 s en moverse tras la orden (enlace S3-DevKit)
# Medido con el LiDAR: el carro gira ~22 grados mas que el tope (el DevKit manda el giro cada
# 200 ms y despues del corte sigue la inercia). Tope 3 -> ~20 grados, 18 -> ~40, 25 -> ~50;
# frente a una pared el tope 1 dio ~11.
INERCIA_GRADOS = 18


def rumbo_caja(caja, campo=60.0):
    """Rumbo en grados del centro horizontal de la caja. None si la caja no sirve."""
    if not isinstance(caja, list) or len(caja) != 4:
        return None
    try:
        centro = (float(caja[0]) + float(caja[2])) / 2000.0
    except (TypeError, ValueError):
        return None
    return (0.5 - centro) * float(campo)


def confirmaciones(previa, seguidas, visible, caja, campo=60.0, giro=0.0):
    """(seguidas, caja). Dos seguidas solo si esta caja mira casi al mismo rumbo que la anterior.
    giro es lo que el carro ya giro desde la foto previa: el objeto se mueve en la imagen."""
    if not visible:
        return 0, None
    ahora = rumbo_caja(caja, campo)
    antes = rumbo_caja(previa, campo)
    if ahora is None:
        return 0, None
    if antes is None:
        return 1, caja
    esperado = antes - float(giro or 0)
    salto = abs((ahora - esperado + 180.0) % 360.0 - 180.0)
    margen = TOLERANCIA_CAJA + (20.0 if giro else 0.0)
    return (seguidas + 1, caja) if salto <= margen else (1, caja)


def esperar_otra_foto(accion, fuente, seguidas, meta_fija):
    """La doble foto frena una deteccion nueva que va a avanzar o a dar por llegada.
    Si ya se giro hacia el objeto, el avance siguiente si se hace: si no, el carro lo ve y no va.
    El avance que sale de la memoria se ejecuta. Llegar por memoria exige la meta ya fijada."""
    fuente = str(fuente or "")
    if accion == "avanzar" and fuente.startswith("camara") and seguidas < 2 and not meta_fija:
        return True
    if accion == "parar" and seguidas < 2 and not (meta_fija and not fuente.startswith("camara")):
        return True
    return False


def confirmar_con_vlm(vision, consultar):
    """True si esta foto tiene que pasar por el modelo grande antes de fijar la meta.

    YOLO solo busca. El modelo de AWS mira cada foto. La meta se fija cuando el
    tambien lo confirma dos veces seguidas. Si YOLO no ve nada, AWS igual mira.
    """
    if not isinstance(vision, dict) or vision.get("visible") is True:
        return True
    return bool(consultar)


def velocidades_mando(datos):
    """izq/der del mando: enteros en [-140, 140]. ValueError si no."""
    lados = []
    for clave in ("izq", "der"):
        valor = datos.get(clave) if isinstance(datos, dict) else None
        if type(valor) is not int or not -PWM_MANDO <= valor <= PWM_MANDO:
            raise ValueError("velocidad")
        lados.append(valor)
    return lados


def seguir_busqueda(accion, sentido, _frente_libre, pasos_sin_ver):
    """Si el objeto se ve, va hacia el. Si no, explora con el esquive del LiDAR para no chocar."""
    if accion == "parar":
        return "parar", sentido, 0
    if accion == "avanzar":
        return "avanzar", sentido, 0
    if accion == "girar_izquierda":
        return "girar_izquierda", 1, 0
    if accion == "girar_derecha":
        return "girar_derecha", -1, 0
    if accion == "retroceder":
        return "retroceder", sentido, 0
    sentido = -1 if sentido < 0 else 1
    return "explorar", sentido, pasos_sin_ver + 1


def llegada(accion, estado, parada_inicial, ordenes, confirmado=False):
    if accion == "parar":
        return "llegue"
    if ordenes < 1 or not isinstance(estado, dict):
        return "seguir"
    parada = estado.get("ultimaParada") or ""
    if estado.get("activa"):
        return "seguir"
    if parada == parada_inicial:
        return "seguir"
    if "Parado al lado" in parada:
        # El firmware frena ante cualquier cosa a menos de ~23 cm: puede ser una silla que se
        # cruzo. La camara y el LiDAR confirman en el siguiente paso si de verdad es el objetivo.
        return "seguir"
    if parada not in ("Ninguna", "STOP o cambio de configuracion", "Orden cumplida", ""):
        return "fallo"
    return "seguir"


class Vigia:
    """Cuenta revisiones fallidas seguidas. Dos seguidas bastan para parar el carro."""

    def __init__(self, tolerancia=2):
        self.tolerancia = tolerancia
        self.fallos = 0

    def anotar(self, revision):
        """revision: respuesta del monitor o None. Devuelve la lista de caidos si hay que parar."""
        if isinstance(revision, dict) and revision.get("listo") is True:
            self.fallos = 0
            return None
        self.fallos += 1
        if self.fallos < self.tolerancia:
            return None
        if isinstance(revision, dict) and isinstance(revision.get("faltan"), list) and revision["faltan"]:
            return [str(nombre) for nombre in revision["faltan"]]
        return ["monitor"]


def topes_orden(accion, decision):
    """{"grados", "ms"} para que el carro corte la orden solo, sin esperar el STOP por la red.
    El giro se corta por el giroscopio; el tiempo es el respaldo (un poco mas largo)."""
    if not isinstance(decision, dict):
        return {}
    segundos = decision.get("segundos")
    if type(segundos) not in (int, float) or segundos <= 0:
        return {}
    segundos = min(3.0, float(segundos))
    if accion in ("girar_izquierda", "girar_derecha"):
        grados = segundos * GRADOS_POR_SEGUNDO
        rumbo = decision.get("rumbo")
        if type(rumbo) in (int, float) and rumbo:
            grados = min(grados, abs(float(rumbo)))
        if decision.get("giro_visual") is True:
            # El giro observado siguió varios grados tras el corte del PWM.
            return {"grados": 4, "ms": 650}
        grados = max(1, min(360, int(round(grados)) - INERCIA_GRADOS))
        return {"grados": grados, "ms": int(segundos * 1800 + ARRANQUE_MS + 300)}
    if accion in ("avanzar", "retroceder"):
        return {"ms": int(segundos * 1000 + ARRANQUE_MS)}
    return {}


def _objetivo_de(vision):
    if not isinstance(vision, dict) or vision.get("visible") is not True:
        return None
    for objeto in vision.get("objetos") or []:
        if isinstance(objeto, dict) and objeto.get("objetivo"):
            return objeto
    return None


def _se_cruzan(a, b):
    """Las cajas se tocan y el centro de una cae dentro de la otra."""
    if not (isinstance(a, list) and isinstance(b, list) and len(a) == 4 and len(b) == 4):
        return False
    if a[2] < b[0] or b[2] < a[0] or a[3] < b[1] or b[3] < a[1]:
        return False
    dentro = lambda caja, x, y: caja[0] <= x <= caja[2] and caja[1] <= y <= caja[3]
    return dentro(b, (a[0] + a[2]) / 2, (a[1] + a[3]) / 2) or dentro(a, (b[0] + b[2]) / 2, (b[1] + b[3]) / 2)


def fusionar(yolo, vlm):
    """El VLM fija el objetivo si esta muy seguro o si YOLO vio el objetivo en el mismo sitio.
    Con duda y sin YOLO (una pata de mesa marcada como botella con 0.65-0.85) no cuenta."""
    elegido = _objetivo_de(vlm)
    if elegido is None:
        return vlm
    confianza = elegido.get("confianza")
    if type(confianza) not in (int, float) or confianza >= VLM_SOLO:
        return vlm
    del_yolo = _objetivo_de(yolo)
    if del_yolo is not None and _se_cruzan(elegido.get("caja"), del_yolo.get("caja")):
        return vlm
    salida = dict(vlm)
    salida["objetos"] = [dict(o, objetivo=False) if o is elegido else o for o in vlm.get("objetos") or []]
    salida.update(visible=False, caja=None, lado="indeterminada")
    return salida
