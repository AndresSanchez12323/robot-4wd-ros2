"""Reglas de la saga: cuando se llego, como seguir buscando y cuando hay que parar."""

ACCIONES = ("explorar", "avanzar", "girar_izquierda", "girar_derecha", "retroceder", "parar")
PWM_MANDO = 140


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
    if parada not in ("Ninguna", "STOP o cambio de configuracion", ""):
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
