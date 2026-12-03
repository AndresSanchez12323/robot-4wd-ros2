"""Cola del puente: AWS deja aqui cada peticion al robot y el agente del Victus la recoge.

El Victus no recibe conexiones de internet; es el agente quien llama a AWS (HTTPS saliente),
pregunta "hay algo para el carro?" y devuelve la respuesta. Una peticion que nadie recogio a
tiempo se descarta: nunca llega tarde al carro una orden vieja.
"""

import itertools
import threading
import time
from collections import deque

CONECTADO_SEGUNDOS = 3.0
RUTAS = ("/salud", "/telemetria", "/estado", "/captura", "/mirar", "/permiso", "/soltar", "/orden")
CABECERAS = ("Authorization", "Content-Type", "X-Entrada")


class Desconectado(Exception):
    """No hay agente del Victus escuchando."""


class Puente:
    def __init__(self, reloj=time.monotonic):
        self.reloj = reloj
        self.cond = threading.Condition()
        self.cola = deque()
        self.pendientes = {}
        self.ids = itertools.count(1)
        self.escuchando = 0
        self.ultimo_contacto = float("-inf")

    def conectado(self):
        with self.cond:
            return self.escuchando > 0 or self.reloj() - self.ultimo_contacto < CONECTADO_SEGUNDOS

    def pedir(self, metodo, ruta, cabeceras, cuerpo, espera):
        """Encola y espera la respuesta del Victus. Devuelve (codigo, tipo, cuerpo_b64)."""
        if not self.conectado():
            raise Desconectado()
        with self.cond:
            ident = str(next(self.ids))
            vence = self.reloj() + espera
            pedido = {"id": ident, "metodo": metodo, "ruta": ruta, "cabeceras": cabeceras,
                      "cuerpo": cuerpo, "vence": vence, "respuesta": None}
            self.pendientes[ident] = pedido
            self.cola.append(pedido)
            self.cond.notify_all()
            while pedido["respuesta"] is None:
                restante = vence - self.reloj()
                if restante <= 0:
                    break
                self.cond.wait(restante)
            self.pendientes.pop(ident, None)
            if pedido["respuesta"] is None:
                raise TimeoutError()
            return pedido["respuesta"]

    def siguiente(self, espera):
        """Long-poll del agente: el pedido mas viejo que siga vigente, o None."""
        with self.cond:
            self.escuchando += 1
            self.ultimo_contacto = self.reloj()
            try:
                fin = self.reloj() + espera
                while True:
                    while self.cola:
                        pedido = self.cola.popleft()
                        restante = pedido["vence"] - self.reloj()
                        if restante > 0.05 and pedido["id"] in self.pendientes:
                            return {"id": pedido["id"], "metodo": pedido["metodo"], "ruta": pedido["ruta"],
                                    "cabeceras": pedido["cabeceras"], "cuerpo": pedido["cuerpo"],
                                    "segundos": round(restante, 2)}
                    restante = fin - self.reloj()
                    if restante <= 0:
                        return None
                    self.cond.wait(restante)
            finally:
                self.escuchando -= 1
                self.ultimo_contacto = self.reloj()

    def responder(self, ident, codigo, tipo, cuerpo):
        with self.cond:
            self.ultimo_contacto = self.reloj()
            pedido = self.pendientes.get(ident)
            if pedido is None:
                return False
            pedido["respuesta"] = (codigo, tipo, cuerpo)
            self.cond.notify_all()
            return True


def ruta_permitida(ruta):
    return ruta in RUTAS


def respuesta_valida(datos):
    if not isinstance(datos, dict) or not isinstance(datos.get("id"), str):
        return False
    codigo, tipo, cuerpo = datos.get("codigo"), datos.get("tipo"), datos.get("cuerpo")
    return (type(codigo) is int and 100 <= codigo <= 599 and isinstance(tipo, str) and len(tipo) <= 100
            and isinstance(cuerpo, str))
