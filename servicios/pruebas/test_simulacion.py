"""El carro del plano hace la mision con el mismo VLA. No mueve motores."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from simulacion.banco import evaluar
from simulacion.mision import PATAS_SALON, correr
from vla.logica import decidir


def _lidar(celdas=None):
    base = {a: 3000 for a in range(-175, 180, 10)}
    base.update(celdas or {})
    return {"falla": False, "radio": 150, "frente_libre": True, "cerca": False,
            "celdas": [[float(a), d] for a, d in sorted(base.items())]}


def _vista(caja):
    return {"visible": caja is not None, "objeto": "botella", "caja": caja}


class Plano(unittest.TestCase):
    def test_la_botella_al_frente_se_alcanza(self):
        resultado = correr((2800, 2000))
        self.assertTrue(resultado["llego"], resultado["detalle"])
        self.assertFalse(resultado["choque"])
        self.assertLess(resultado["distancia"], 500)

    def test_la_botella_a_la_izquierda_sigue_en_la_foto(self):
        resultado = correr((2600, 2700))
        self.assertTrue(resultado["llego"], resultado["detalle"])
        self.assertNotIn("perdida", [paso["accion"] for paso in resultado["pasos"]])
        self.assertLess(resultado["distancia"], 500)

    def test_la_botella_detras_se_encuentra(self):
        resultado = correr((400, 2000), pasos=60)
        self.assertTrue(resultado["llego"], resultado["detalle"])
        self.assertFalse(resultado["choque"])

    def test_la_botella_en_el_borde_sigue_en_la_foto(self):
        resultado = correr((2600, 2850))
        self.assertTrue(resultado["llego"], resultado["detalle"])
        self.assertNotIn("perdida", [paso["accion"] for paso in resultado["pasos"]])

    def test_la_pata_no_cuenta_como_la_botella(self):
        resultado = correr((2800, 2000), patas=((1800, 2000, 40),))
        self.assertFalse(resultado["choque"], resultado["detalle"])
        self.assertFalse(resultado["llego"], resultado["detalle"])
        self.assertGreater(resultado["distancia"], 800)

    def test_el_salon_con_muchos_obstaculos_no_choca(self):
        resultado = correr((4200, 2600), pasos=80, patas=PATAS_SALON)
        acciones = [paso["accion"] for paso in resultado["pasos"]]
        self.assertFalse(resultado["choque"], resultado["detalle"])
        self.assertFalse(resultado["llego"], resultado["detalle"])
        self.assertIn("perdida", acciones)
        self.assertGreater(resultado["distancia"], 2000)

    def test_el_banco_respeta_los_topes_del_firmware(self):
        informes = evaluar()
        fallos = [item["nombre"] + ": " + fallo for item in informes for fallo in item["fallos"]]
        self.assertEqual(fallos, [])

    def test_repite_lo_medido_en_el_salon(self):
        # Caja diminuta con dos ecos: se queda el lejano, no la pata de 685 mm.
        lejos = decidir("botella", _vista([470, 430, 530, 520]), _lidar({0: 1938, 5: 685}))
        self.assertEqual(lejos["distancia"], 1938)
        self.assertEqual(lejos["accion"], "avanzar")
        # La pata que llena la foto no es llegada.
        self.assertEqual(decidir("botella", _vista([0, 0, 1000, 980]), _lidar({5: 200}))["accion"], "retroceder")
        # 140 mm es contacto.
        self.assertEqual(decidir("botella", _vista([450, 400, 550, 700]), _lidar({5: 140}))["accion"], "retroceder")
        # Botella en el borde izquierdo: un paso, no el giro completo.
        borde = decidir("botella", _vista([50, 400, 150, 600]), _lidar())
        self.assertEqual(borde["accion"], "girar_izquierda")
        self.assertAlmostEqual(borde["rumbo"], 17.0)


if __name__ == "__main__":
    unittest.main()
