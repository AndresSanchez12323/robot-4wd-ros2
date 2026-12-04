"""Estado de la mision y lista de decisiones, separados de quien decide."""

import threading

CAMPOS = ("estado", "detalle", "lugares", "nombres", "lugar", "accion", "servicios")


def inicial():
    return {"estado": "quieto", "detalle": "Esperando una frase", "lugares": [], "nombres": [],
            "lugar": "", "accion": "", "servicios": {}}


def anotar(bitacora, actual, limite=60):
    """Guarda un paso solo cuando cambia la decision, para poder copiar la lista."""
    if not isinstance(bitacora, list) or not isinstance(actual, dict):
        return bitacora
    paso = {campo: str(actual.get(campo) or "")[:200] for campo in ("estado", "detalle", "lugar", "accion")}
    if bitacora and all(bitacora[-1].get(campo) == paso[campo] for campo in paso):
        return bitacora
    bitacora.append(paso)
    if len(bitacora) > limite:
        del bitacora[:-limite]
    return bitacora


CAMPOS_PERCEPCION = ("objetivo", "imagen", "objetos", "caja", "celdas", "radio", "rumbo", "distancia",
                     "fuente", "modelo", "accion", "motivo")


def limpiar_percepcion(datos):
    if not isinstance(datos, dict):
        raise ValueError("percepcion")
    salida = {campo: datos.get(campo) for campo in CAMPOS_PERCEPCION}
    imagen = salida["imagen"]
    if imagen is not None and (not isinstance(imagen, str) or len(imagen) > 1_800_000):
        raise ValueError("imagen")
    objetos = salida["objetos"] if isinstance(salida["objetos"], list) else []
    salida["objetos"] = [obj for obj in (_objeto(item) for item in objetos[:16]) if obj]
    celdas = salida["celdas"] if isinstance(salida["celdas"], list) else []
    salida["celdas"] = celdas[:72]
    for campo in ("objetivo", "fuente", "accion", "motivo"):
        salida[campo] = str(salida[campo] or "")[:200]
    salida["modelo"] = str(salida.get("modelo") or "")[:40]
    return salida


def _objeto(obj):
    if not isinstance(obj, dict):
        return None
    limpio = {"etiqueta": obj.get("etiqueta"), "caja": obj.get("caja"), "objetivo": obj.get("objetivo") is True}
    confianza = obj.get("confianza")
    if isinstance(confianza, (int, float)) and 0 <= float(confianza) <= 1:
        limpio["confianza"] = round(float(confianza), 2)
    return limpio


class Registro:
    def __init__(self):
        self.candado = threading.Lock()
        self.mision = inicial()
        self.pasos = []
        self.vista = None
        self.numero = 0

    def percibir(self, datos):
        limpia = limpiar_percepcion(datos)
        with self.candado:
            self.numero += 1
            limpia["numero"] = self.numero
            self.vista = limpia

    def percepcion(self, con_imagen):
        with self.candado:
            if not self.vista:
                return {"numero": 0}
            datos = dict(self.vista)
        if not con_imagen:
            datos.pop("imagen", None)
        return datos

    def publicar(self, cambios):
        if not isinstance(cambios, dict):
            raise ValueError("cambios")
        utiles = {campo: valor for campo, valor in cambios.items() if campo in CAMPOS}
        if not utiles:
            raise ValueError("cambios")
        with self.candado:
            self.mision.update(utiles)
            anotar(self.pasos, self.mision)

    def reiniciar(self):
        with self.candado:
            self.mision = inicial()
            self.pasos = []

    def leer(self):
        with self.candado:
            datos = dict(self.mision)
            datos["bitacora"] = [dict(paso) for paso in self.pasos]
        return datos
