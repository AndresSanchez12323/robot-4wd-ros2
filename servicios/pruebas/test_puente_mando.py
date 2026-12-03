"""Pruebas del puente Victus <-> AWS y del mando PS4. No hablan con el carro."""

import base64
import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orquestador.logica import velocidades_mando
from puente.logica import Desconectado, Puente, respuesta_valida, ruta_permitida
from robot.logica import mando_disponible, robot_util, velocidades


class Reloj:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class PuenteCola(unittest.TestCase):
    def test_sin_agente_no_encola(self):
        with self.assertRaises(Desconectado):
            Puente().pedir("GET", "/estado", {}, "", 1)

    def test_ida_y_vuelta_con_agente(self):
        puente = Puente()
        recibido = {}

        def agente():
            while True:
                pedido = puente.siguiente(2)
                if pedido:
                    recibido.update(pedido)
                    puente.responder(pedido["id"], 200, "application/json", base64.b64encode(b'{"ok":1}').decode())
                    return
        hilo = threading.Thread(target=agente, daemon=True)
        hilo.start()
        time.sleep(0.05)
        codigo, tipo, cuerpo = puente.pedir("POST", "/orden", {"X-Entrada": "graphql"}, "e30=", 2)
        self.assertEqual((codigo, tipo, base64.b64decode(cuerpo)), (200, "application/json", b'{"ok":1}'))
        self.assertEqual((recibido["ruta"], recibido["metodo"], recibido["cuerpo"]), ("/orden", "POST", "e30="))
        hilo.join(1)

    def test_sin_respuesta_vence(self):
        puente = Puente()
        hilo = threading.Thread(target=puente.siguiente, args=(0.5,), daemon=True)
        hilo.start()
        time.sleep(0.05)
        inicio = time.monotonic()
        with self.assertRaises(TimeoutError):
            puente.pedir("GET", "/estado", {}, "", 0.3)
        self.assertLess(time.monotonic() - inicio, 1.0)

    def test_orden_vieja_no_llega_al_carro(self):
        reloj = Reloj()
        puente = Puente(reloj)
        puente.ultimo_contacto = reloj()
        resultado = []
        hilo = threading.Thread(target=lambda: resultado.append(self._pedir(puente)), daemon=True)
        hilo.start()
        time.sleep(0.05)
        reloj.t += 5
        with puente.cond:
            puente.cond.notify_all()
        hilo.join(1)
        self.assertIsNone(puente.siguiente(0))

    @staticmethod
    def _pedir(puente):
        try:
            return puente.pedir("POST", "/orden", {}, "", 1)
        except TimeoutError:
            return "vencida"

    def test_responder_id_desconocido(self):
        self.assertFalse(Puente().responder("99", 200, "x", ""))

    def test_rutas_y_respuestas(self):
        self.assertTrue(ruta_permitida("/orden"))
        self.assertTrue(ruta_permitida("/mirar"))
        self.assertFalse(ruta_permitida("/puente/siguiente"))
        self.assertFalse(ruta_permitida("/../etc"))
        self.assertTrue(respuesta_valida({"id": "1", "codigo": 200, "tipo": "a", "cuerpo": ""}))
        self.assertFalse(respuesta_valida({"id": "1", "codigo": 999, "tipo": "a", "cuerpo": ""}))
        self.assertFalse(respuesta_valida({"id": 1, "codigo": 200, "tipo": "a", "cuerpo": ""}))
        self.assertFalse(respuesta_valida({"id": "1", "codigo": True, "tipo": "a", "cuerpo": ""}))


class Mando(unittest.TestCase):
    def test_velocidades_validas(self):
        for validar in (velocidades, velocidades_mando):
            self.assertEqual(validar({"izq": 140, "der": -140}), [140, -140])
            self.assertEqual(validar({"izq": 0, "der": 0}), [0, 0])

    def test_velocidades_invalidas(self):
        for validar in (velocidades, velocidades_mando):
            for malo in ({"izq": 141, "der": 0}, {"izq": 0}, {"izq": 1.5, "der": 0}, {"izq": True, "der": 0},
                         {"izq": "9", "der": 0}, None, []):
                with self.assertRaises(ValueError, msg=str(malo)):
                    validar(malo)

    def test_solo_el_firmware_17_tiene_mando(self):
        self.assertTrue(mando_disponible({"version": "1.7"}))
        self.assertFalse(mando_disponible({"version": "1.6"}))
        self.assertFalse(mando_disponible(None))

    def test_el_robot_acepta_16_y_17(self):
        base = {"enlace": 1, "imu": 1, "lidar": 1, "configurada": 1, "permiso": 1}
        for version in ("1.6", "1.7"):
            self.assertTrue(robot_util(dict(base, version=version)), version)
        self.assertFalse(robot_util(dict(base, version="1.5")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
