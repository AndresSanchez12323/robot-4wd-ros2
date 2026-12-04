"""Lee el carro, resume el LiDAR como el firmware y guarda el permiso para moverlo."""

import math
import threading
import time

ACCIONES = ("explorar", "avanzar", "girar_izquierda", "girar_derecha", "retroceder", "parar", "manual")
VERSIONES = ("1.6", "1.7")
VERSION_MANDO = "1.7"
PWM_MAXIMO = 140
ECO_PROPIO = 80
ANTICIPACION = 150


class Permiso:
    """Hombre muerto: el orquestador lo renueva; si deja de hacerlo, vence y el carro se para."""

    def __init__(self, duracion, reloj=time.monotonic):
        self.duracion = duracion
        self.reloj = reloj
        self.vence = 0.0
        self.avisado = True
        self.candado = threading.Lock()

    def renovar(self):
        with self.candado:
            self.vence = self.reloj() + self.duracion
            self.avisado = False

    def soltar(self):
        with self.candado:
            self.vence = 0.0

    def vigente(self):
        with self.candado:
            return self.reloj() < self.vence

    def recien_vencido(self):
        """True una sola vez, cuando el permiso deja de estar vigente."""
        with self.candado:
            if self.avisado or self.reloj() < self.vence:
                return False
            self.avisado = True
            return True


def robot_util(estado):
    if not isinstance(estado, dict):
        return False
    return (estado.get("version") in VERSIONES and estado.get("enlace") == 1
            and estado.get("imu") == 1 and estado.get("lidar") == 1
            and estado.get("configurada") == 1 and estado.get("permiso") == 1)


def mando_disponible(estado):
    return isinstance(estado, dict) and estado.get("version") == VERSION_MANDO


def velocidades(datos):
    """izq y der enteros en [-140, 140]; negativo es reversa. ValueError si no."""
    lados = []
    for clave in ("izq", "der"):
        valor = datos.get(clave) if isinstance(datos, dict) else None
        if type(valor) is not int or not -PWM_MAXIMO <= valor <= PWM_MAXIMO:
            raise ValueError("velocidad")
        lados.append(valor)
    return lados


def en_marcha(estado):
    return isinstance(estado, dict) and bool(estado.get("activa") or estado.get("moviendo"))


def captura_valida(tipo, bruto):
    return tipo == "image/jpeg" and 4 <= len(bruto) <= 1_200_000 and bruto.startswith(b"\xff\xd8")


def achicar_jpeg(datos, lado=640, calidad=70):
    """Baja la foto al tamaño que usa YOLO. Si no se puede, devuelve la original."""
    if not isinstance(datos, (bytes, bytearray)) or len(datos) < 4:
        return datos
    try:
        import io
        from PIL import Image
        imagen = Image.open(io.BytesIO(datos))
        imagen = imagen.convert("RGB")
        ancho, alto = imagen.size
        mayor = max(ancho, alto)
        if mayor > lado:
            escala = lado / float(mayor)
            imagen = imagen.resize((max(1, int(ancho * escala)), max(1, int(alto * escala))), Image.BILINEAR)
        salida = io.BytesIO()
        imagen.save(salida, format="JPEG", quality=calidad)
        nuevo = salida.getvalue()
    except Exception:
        return bytes(datos)
    if not nuevo.startswith(b"\xff\xd8") or len(nuevo) >= len(datos):
        return bytes(datos)
    return nuevo


def _medida(mapa, indice):
    a, b = mapa[2 * indice], mapa[2 * indice + 1]
    if not a:
        return b
    if not b:
        return a
    return min(a, b)


def _relativo(celda, frente, horario):
    angulo = celda * 10.0 + 5.0 - frente
    while angulo > 180.0:
        angulo -= 360.0
    while angulo <= -180.0:
        angulo += 360.0
    return -angulo if horario else angulo


def resumen_lidar(estado):
    mapa = estado.get("mapa") if isinstance(estado, dict) else None
    if not isinstance(mapa, list) or len(mapa) != 72 or any(type(v) is not int or v < 0 or v > 12000 for v in mapa):
        return {"falla": True, "cerca": False, "frente_libre": False}
    frente, radio = estado.get("frente"), estado.get("radio")
    if type(frente) is not int or type(radio) is not int:
        return {"falla": True, "cerca": False, "frente_libre": False}
    horario = bool(estado.get("horario"))
    limite = radio + 80
    cerca = False
    margen = radio + 100
    bloqueado = False
    celdas = []
    for i in range(36):
        grados = _relativo(i, frente, horario)
        distancia = _medida(mapa, i)
        celdas.append([round(grados, 1), distancia if distancia >= ECO_PROPIO else 0])
        if abs(grados) <= 30 and ECO_PROPIO <= distancia < limite:
            cerca = True
        radianes = math.radians(grados)
        x, y = math.cos(radianes), math.sin(radianes)
        if x <= 0 or distancia < ECO_PROPIO:
            continue
        ancho = margen + distancia * 0.08716
        px, py = distancia * x, abs(distancia * y)
        dx = px - ANTICIPACION if px > ANTICIPACION else 0.0
        if dx * dx + py * py <= ancho * ancho:
            bloqueado = True
    celdas.sort()
    return {"falla": not estado.get("lidar"), "cerca": cerca, "frente_libre": not bloqueado,
            "radio": radio, "celdas": celdas}
