"""Pruebas de los servicios. No hablan con el carro ni arrancan motores."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import time

from bitacora.logica import Registro, anotar
from catalogo.logica import anotar_palabra, cargar, nombre_visto, pistas_de, valido
from comun.servicio import token_valido
from llm.logica import catalogo_valido, normalizar
from monitor.logica import revisar
from orquestador.logica import (Vigia, confirmaciones, confirmar_con_vlm, esperar_otra_foto,
                                fusionar, llegada, seguir_busqueda, topes_orden)
from robot.logica import Permiso, achicar_jpeg, aclarar, consulta_mision, en_marcha, resumen_lidar, robot_util
from vla.logica import anotar_mapa, decidir, objetos_lidar
from vlm.logica import extraer, gpu_exigida_lista, jpeg_valido, mensaje, ver
from detector.logica import armar, clases_para

CATALOGO = [
    {"id": 1, "nombre": "gaseosa", "pistas": ["soda"]},
    {"id": 2, "nombre": "celular", "pistas": ["telefono"]},
    {"id": 3, "nombre": "bolsa", "pistas": ["bag"]},
]


class Token(unittest.TestCase):
    def test_solo_el_bearer_exacto(self):
        class Pedido:
            def __init__(self, valor):
                self.headers = {"Authorization": valor}
        self.assertTrue(token_valido(Pedido("Bearer secreto"), "secreto"))
        self.assertFalse(token_valido(Pedido("Bearer otro"), "secreto"))
        self.assertFalse(token_valido(Pedido("secreto"), "secreto"))


class Lenguaje(unittest.TestCase):
    def test_lista_en_orden_y_rechazo_fuera_del_catalogo(self):
        self.assertEqual(normalizar('{"lugares":[1, 2, 3]}', CATALOGO)["nombres"], ["gaseosa", "celular", "bolsa"])
        self.assertEqual(normalizar('```json\n{"lugares":["2"]}\n```', CATALOGO)["lugares"], [2])
        with self.assertRaises(ValueError):
            normalizar('{"lugares":[9]}', CATALOGO)
        with self.assertRaises(ValueError):
            normalizar('{"lugares":[]}', CATALOGO)
        self.assertFalse(catalogo_valido([{"id": 1, "nombre": "", "pistas": []}]))

    def test_objetos_libres_fuera_del_catalogo(self):
        salida = normalizar('{"objetivos":[2, "Taza", "gaseosa"]}', CATALOGO)
        self.assertEqual(salida["lugares"], [2, 0, 1])
        self.assertEqual(salida["nombres"], ["celular", "taza", "gaseosa"])
        with self.assertRaises(ValueError):
            normalizar('{"objetivos":["rm -rf /"]}', CATALOGO)

    def test_el_archivo_conserva_los_lugares_y_agrega_objetos(self):
        catalogo = cargar()
        self.assertTrue(valido(catalogo))
        self.assertTrue(catalogo_valido(catalogo))
        self.assertIn("soda", pistas_de("gaseosa", catalogo))
        nombres = {lugar["id"]: lugar["nombre"] for lugar in catalogo}
        self.assertEqual(nombres[1], "cocina")
        self.assertEqual(nombres[2], "baño")
        self.assertEqual(nombres[3], "garaje")
        self.assertEqual(nombres[4], "salida")
        self.assertEqual(nombres[5], "gaseosa")
        self.assertEqual(nombres[6], "celular")
        self.assertEqual(nombres[7], "bolsa")
        self.assertEqual(nombres[16], "mochila")
        self.assertEqual(nombres[17], "cuaderno")
        self.assertEqual(nombres[23], "computador")
        self.assertEqual(nombres[27], "regla")
        self.assertEqual(nombres[28], "reloj")
        lista = [dict(item) for item in catalogo]
        with tempfile.TemporaryDirectory() as carpeta:
            ruta = Path(carpeta) / "catalogo.json"
            self.assertTrue(anotar_palabra("Persona", lista, ruta))
            self.assertEqual(lista[-1]["nombre"], "persona")
            self.assertFalse(anotar_palabra("persona", lista, ruta))
            self.assertEqual(cargar(ruta)[-1]["nombre"], "persona")
            self.assertFalse(anotar_palabra("rm -rf", lista, ruta))
        llena = [{"id": n, "nombre": "cosa%d" % n, "pistas": []} for n in range(1, 81)]
        self.assertTrue(valido(llena))
        self.assertFalse(anotar_palabra("extra", llena, Path("/tmp/no-se-escribe.json")))
        self.assertEqual(len(llena), 80)


def _lidar(celdas=None, radio=150):
    """36 celdas de 10 grados, todas a 3 m salvo las indicadas {angulo: distancia}."""
    base = {a: 3000 for a in range(-175, 180, 10)}
    base.update(celdas or {})
    return {"falla": False, "cerca": False, "frente_libre": True, "radio": radio,
            "celdas": [[float(a), d] for a, d in sorted(base.items())]}


def _vista(caja):
    return {"visible": caja is not None, "objeto": "gaseosa", "caja": caja}


class Accion(unittest.TestCase):
    def test_la_caja_da_el_rumbo_y_el_lidar_la_distancia(self):
        # Caja centrada: rumbo 0, el LiDAR ve algo a 900 mm en el frente -> avanza.
        decision = decidir("gaseosa", _vista([450, 400, 550, 700]), _lidar({5: 900, -5: 950}))
        self.assertEqual(decision["accion"], "avanzar")
        # Dos ecos parecidos: se queda el que cuadra con el ancho de la caja, no el mas corto.
        self.assertEqual(decision["distancia"], 950)
        self.assertEqual(decision["fuente"], "camara+lidar")
        self.assertEqual(decision["memoria"]["pasos"], 0)
        # A 300 mm todavia falta: el tope es radio 150 + 130 = 280 mm, antes de donde frena el firmware.
        cerca = [200, 100, 800, 900]
        self.assertEqual(decidir("gaseosa", _vista(cerca), _lidar({5: 300}))["accion"], "avanzar")
        self.assertEqual(decidir("gaseosa", _vista(cerca), _lidar({5: 260}))["accion"], "parar")
        self.assertEqual(decidir("gaseosa", _vista(cerca), _lidar({5: 180}))["accion"], "parar")
        # Caja a la izquierda, a 24 grados: un paso corto, no el giro completo que la saca de la foto.
        izquierda = decidir("gaseosa", _vista([50, 400, 150, 600]), _lidar())
        self.assertEqual(izquierda["accion"], "girar_izquierda")
        self.assertAlmostEqual(izquierda["rumbo"], 17.0)
        self.assertAlmostEqual(izquierda["segundos"], 0.15)
        self.assertAlmostEqual(izquierda["memoria"]["rumbo"], 7.0)
        self.assertEqual(decidir("gaseosa", _vista([850, 400, 950, 600]), _lidar())["accion"], "girar_derecha")
        # 140 mm es menos que el radio: contacto, no llegada.
        self.assertEqual(decidir("botella", _vista([450, 400, 550, 700]), _lidar({5: 140}))["accion"], "retroceder")
        # Caja diminuta: cuadra el eco lejano, no la pata cercana del mismo sector.
        lejos = decidir("botella", _vista([470, 430, 530, 520]), _lidar({0: 1938, 5: 685}))
        self.assertEqual(lejos["distancia"], 1938)
        self.assertEqual(lejos["accion"], "avanzar")
        # La pata que llena la foto no se da por llegada.
        self.assertEqual(decidir("botella", _vista([0, 0, 1000, 980]), _lidar({5: 200}))["accion"], "retroceder")
        # Girar con algo a 160 mm barre la esquina: primero retrocede.
        self.assertEqual(decidir("bolsa", _vista(None), _lidar({20: 160}))["accion"], "retroceder")
        # Se corrige antes de avanzar hasta que la botella se salga de la imagen.
        for caja, accion in (([250, 400, 420, 700], "girar_izquierda"),
                             ([580, 400, 750, 700], "girar_derecha")):
            paso = decidir("gaseosa", _vista(caja), _lidar({5: 900}))
            self.assertEqual(paso["accion"], accion)
            self.assertEqual(topes_orden(accion, paso), {"grados": 4, "ms": 650})
        # Sin objetivo y sin memoria: no avanza a ciegas, gira para revisar otra parte.
        busca = decidir("bolsa", _vista(None), _lidar())
        self.assertEqual(busca["accion"], "girar_izquierda")
        self.assertEqual(busca["fuente"], "barrido")
        # LiDAR caido: para.
        self.assertEqual(decidir("bolsa", _vista(None), {"falla": True})["accion"], "parar")

    def test_botella_cercana_con_pared_detras(self):
        vista = _vista([385, 0, 605, 900])
        decision = decidir("botella", vista, _lidar({0: 265, 5: 620, -5: 625}))
        self.assertTrue(decision["llegada_confirmada"])
        self.assertEqual(decision["distancia"], 265)
        sin_eco = decidir("botella", vista, _lidar({0: 625, 5: 620, -5: 625}))
        self.assertFalse(sin_eco.get("llegada_confirmada"))
        self.assertEqual(sin_eco["segundos"], 0.24)

    def test_el_lidar_sigue_al_objeto_cuando_la_camara_lo_pierde(self):
        # Si la camara ve el objetivo, el rodeo en curso se deja: antes giraba lejos de la botella pegada.
        rodeando = {"rodeo": {"lado": -1, "fase": "girado", "intentos": 1}}
        vuelve = decidir("botella", _vista([50, 0, 344, 871]), _lidar({5: 400, -5: 400}), rodeando)
        self.assertEqual(vuelve["accion"], "girar_izquierda")
        self.assertNotIn("rodeo", vuelve["memoria"])
        # Lo que tapa el pasillo cae dentro de la caja de la botella: es ella, no se rodea.
        botella = decidir("botella", _vista([440, 0, 560, 666]), _lidar({-5: 900, 5: 535}))
        self.assertEqual(botella["accion"], "avanzar")
        self.assertEqual(botella["distancia"], 535)
        pegada = decidir("botella", _vista([200, 0, 800, 900]), _lidar({-5: 900, 5: 260}))
        self.assertEqual(pegada["accion"], "parar")
        memoria = {"rumbo": 2.0, "distancia": 700, "pasos": 0}
        sigue = decidir("gaseosa", _vista(None), _lidar({5: 600}), memoria)
        self.assertEqual(sigue["accion"], "girar_izquierda")
        self.assertEqual(sigue["fuente"], "fino")
        self.assertEqual(sigue["memoria"]["barrido"]["ancho"], 1)
        # A 400 mm, viniendo de lejos, no es llegada: sigue el barrido, ahora a la derecha.
        pegado = decidir("gaseosa", _vista(None), _lidar({5: 400}), sigue["memoria"])
        self.assertEqual(pegado["accion"], "girar_derecha")
        self.assertEqual(pegado["memoria"]["barrido"]["ancho"], 3)
        self.assertNotIn("rumbo", pegado["memoria"])
        # Con la botella fuera de la foto, un eco a 17 cm no confirma llegada.
        cerca = decidir("botella", _vista(None), _lidar({0: 170}),
                        {"rumbo": 3.0, "distancia": 320, "pasos": 1})
        self.assertFalse(cerca.get("llegada_confirmada", False))
        self.assertNotEqual(cerca["accion"], "avanzar")
        # Una botella cortada al borde y un eco frontal no confirman el mismo objeto.
        al_borde = decidir("botella", _vista([960, 300, 1000, 700]), _lidar({0: 200}))
        self.assertFalse(al_borde.get("llegada_confirmada", False))
        self.assertNotEqual(al_borde["accion"], "avanzar")
        # De 1288 mm a 178 mm en un paso no es la misma botella: algo se cruzo, no se da por llegada.
        cruzado = decidir("botella", _vista(None), _lidar({5: 178}), {"rumbo": 1.0, "distancia": 1288, "pasos": 1})
        self.assertNotEqual(cruzado["accion"], "parar")
        # La acaba de perder: el primer paso del barrido es a la izquierda, de 17 grados.
        sigue_frente = decidir("gaseosa", _vista(None), _lidar(), memoria)
        self.assertEqual(sigue_frente["accion"], "girar_izquierda")
        self.assertAlmostEqual(sigue_frente["rumbo"], 17.0)
        # La memoria caduca: se busca de nuevo (lo que esta al frente ya lo miro la camara).
        caduca = decidir("gaseosa", _vista(None), _lidar({5: 600}), {"rumbo": 2.0, "distancia": 700, "pasos": 5})
        self.assertEqual(caduca["fuente"], "barrido")
        # Aunque se perdio por la derecha, el barrido empieza con un paso a la izquierda.
        self.assertEqual(decidir("gaseosa", _vista(None), _lidar(),
                                 {"rumbo": -40.0, "distancia": 0, "pasos": 1})["accion"], "girar_izquierda")
        # 1 a la izquierda, 3 a la derecha, 5 a la izquierda. Cada uno es el giro minimo.
        mem, lados = {"rumbo": 2.0, "distancia": 800, "pasos": 0}, []
        for _ in range(1 + 3 + 5):
            paso = decidir("botella", _vista(None), _lidar(), mem)
            self.assertAlmostEqual(abs(paso["rumbo"]), 17.0)
            lados.append(1 if paso["accion"] == "girar_izquierda" else -1)
            mem = paso["memoria"]
        self.assertEqual(lados, [1] + [-1] * 3 + [1] * 5)

    def test_un_eco_nuevo_no_se_atribuye_a_la_botella_sin_distancia_previa(self):
        memoria = {"rumbo": 10.0, "distancia": 0, "pasos": 0}
        for distancia in (899, 780):
            paso = decidir("botella", _vista(None), _lidar({5: distancia}), memoria)
            self.assertNotEqual(paso["accion"], "parar")
            self.assertEqual(paso["fuente"], "fino")
            self.assertEqual(paso["distancia"], 0)
            memoria = paso["memoria"]
            self.assertNotIn("distancia", memoria)

    def test_el_lidar_agrupa_objetos_y_descarta_paredes(self):
        objetos = objetos_lidar(_lidar({85: 700, 95: 720, -45: 1500})["celdas"])
        self.assertEqual(len(objetos), 2)
        silla = min(objetos, key=lambda o: o["distancia"])
        self.assertAlmostEqual(silla["angulo"], 90.0)
        self.assertEqual(silla["distancia"], 700)
        # Una pared cercana de 100 grados no es un objeto.
        pared = {a: 900 for a in range(-45, 60, 10)}
        self.assertEqual(objetos_lidar(_lidar(pared)["celdas"]), [])
        # Un objeto justo detras (175 y -175) es uno solo aunque el circulo de la vuelta.
        self.assertEqual(len(objetos_lidar(_lidar({175: 800, -175: 820})["celdas"])), 1)

    def test_busca_girando_hacia_lo_que_ve_el_lidar(self):
        # El LiDAR ve algo a 90 grados a la derecha: gira hacia alli en vez de avanzar a ciegas.
        primero = decidir("bolsa", _vista(None), _lidar({-85: 800, -95: 820}))
        self.assertEqual(primero["accion"], "girar_derecha")
        self.assertEqual(primero["fuente"], "lidar")
        # Caja de botella lejos y una pata a 400 mm en el pasillo: se rodea, no se da por llegada.
        pata = decidir("botella", _vista([470, 430, 530, 520]), _lidar({-5: 400, 0: 400, 5: 400}))
        self.assertTrue(str(pata["accion"]).startswith("girar"))
        self.assertEqual(pata["fuente"], "esquive")
        self.assertEqual(primero["distancia"], 800)
        # Lo ya revisado no se vuelve a mirar: tras girar, el frente anterior queda anotado.
        revisados = primero["memoria"]["busqueda"]["revisados"]
        self.assertTrue(all(r > 0 for r in revisados))
        # Sin objetos pendientes barre en un solo sentido, con pasos cortos, hasta completar la vuelta.
        memoria, acciones = None, []
        for _ in range(40):
            decision = decidir("bolsa", _vista(None), _lidar(), memoria)
            acciones.append(decision["accion"])
            memoria = decision["memoria"]
            if decision["fuente"] == "exploracion":
                break
        self.assertGreater(len(acciones), 12)
        self.assertEqual(set(acciones[:-1]), {"girar_izquierda"})
        self.assertEqual(acciones[-1], "explorar")

    def test_rodea_lo_que_tapa_el_camino(self):
        # La camara ve la botella lejos, pero una pata a 400 mm tapa el pasillo: se rodea.
        # Si la camara ya la perdio, no se da ese giro grande: entra el barrido de pasos cortos.
        lidar = _lidar({5: 1500, -5: 1500, -15: 400, -25: 420})
        primero = decidir("gaseosa", _vista([470, 430, 530, 520]),
                          _lidar({-5: 400, 0: 400, 5: 400}))
        self.assertEqual(primero["accion"], "girar_izquierda")
        self.assertEqual(primero["fuente"], "esquive")
        # Con la botella a la vista no se rodea: el carro va hacia ella.
        hacia = decidir("gaseosa", _vista([450, 400, 550, 700]), lidar)
        self.assertEqual(hacia["accion"], "avanzar")
        self.assertTrue(str(hacia["fuente"]).startswith("camara"))
        self.assertNotIn("rodeo", hacia["memoria"])
        self.assertEqual(primero["memoria"]["rodeo"]["fase"], "girado")
        # La memoria corta del objetivo gira con el carro.
        self.assertLess(primero["memoria"]["rumbo"], -40)
        # Con el pasillo libre tras el giro, pasa al costado; despues vuelve a apuntar.
        paso = decidir("gaseosa", _vista(None), _lidar({55: 1500, 45: 400}), primero["memoria"])
        self.assertEqual(paso["accion"], "avanzar")
        self.assertEqual(paso["memoria"]["rodeo"]["fase"], "paso")
        vuelve = decidir("gaseosa", _vista(None), _lidar({55: 1500}), paso["memoria"])
        self.assertNotIn("rodeo", vuelve["memoria"])
        # Lo que tapa el pasillo cae dentro de la caja de la botella: es ella, no se rodea.
        botella = decidir("botella", _vista([440, 0, 560, 666]), _lidar({-5: 900, 5: 535}))
        self.assertEqual(botella["accion"], "avanzar")
        self.assertEqual(botella["distancia"], 535)
        pegada = decidir("botella", _vista([200, 0, 800, 900]), _lidar({-5: 900, 5: 260}))
        self.assertEqual(pegada["accion"], "parar")
        self.assertTrue(pegada["llegada_confirmada"])
        # La botella alta sigue lejos. El eco lateral pertenece a un obstaculo.
        alta = decidir("botella", _vista([351, 0, 620, 875]), _lidar({-25: 360, 5: 1800}))
        self.assertNotEqual(alta["accion"], "parar")
        self.assertFalse(alta.get("llegada_confirmada", False))
        # Una caja grande al pie de la imagen tampoco basta para dar por llegada una botella.
        solo_camara = decidir("botella", _vista([380, 300, 620, 990]), _lidar())
        self.assertEqual(solo_camara["accion"], "avanzar")
        self.assertFalse(solo_camara.get("llegada_confirmada", False))
        # Tras el rodeo la camara no la ve: no vuelve con un giro grande, barre con el paso minimo.
        self.assertEqual(vuelve["accion"], "girar_izquierda")
        self.assertEqual(vuelve["fuente"], "fino")
        self.assertAlmostEqual(abs(vuelve["rumbo"]), 17.0)
        # Si el pasillo esta libre hasta el objetivo, avanza normal y con tiempo acotado.
        libre = decidir("gaseosa", _vista([450, 400, 550, 700]), _lidar({5: 1500}))
        self.assertEqual(libre["accion"], "avanzar")
        self.assertTrue(0.3 <= libre["segundos"] <= 1.2)

    def test_recuerda_donde_vio_cada_objeto(self):
        # Ve una silla a la izquierda (a 800 mm) mientras busca la gaseosa: queda en el mapa.
        silla = {"visible": False, "objeto": "silla", "caja": None,
                 "objetos": [{"etiqueta": "silla", "caja": [50, 300, 150, 700], "objetivo": False}]}
        vista = decidir("gaseosa", silla, _lidar({25: 800}))
        mapa = vista["memoria"]["entorno"]["mapa"]
        self.assertEqual([o["etiqueta"] for o in mapa], ["silla"])
        # Despues le piden la silla y ya no la ve: va hacia donde la anoto (a su izquierda).
        recuerdo = decidir("silla", _vista(None), _lidar(), {"entorno": vista["memoria"]["entorno"]})
        self.assertEqual(recuerdo["fuente"], "mapa")
        self.assertIn("Recuerdo silla", recuerdo["motivo"])
        # La pose sigue la orden: gira si queda al lado, o avanza si el paso anterior ya lo dejo al frente.
        pose = recuerdo["memoria"]["entorno"]["pose"]
        anterior = vista["memoria"]["entorno"]["pose"]
        self.assertTrue(pose["th"] != anterior["th"] or pose["x"] != anterior["x"] or pose["y"] != anterior["y"])
        # Si llega alineado y cerca y no la ve, la olvida.
        entorno = {"pose": {"x": 0, "y": 0, "th": 0}, "mapa": [{"etiqueta": "silla", "x": 350, "y": 0, "paso": 1}]}
        olvida = decidir("silla", _vista(None), _lidar(), {"entorno": entorno})
        self.assertEqual(olvida["memoria"]["entorno"]["mapa"], [])
        self.assertNotEqual(olvida["fuente"], "mapa")

    def test_objetivo_cortado_en_el_borde(self):
        # Solo se ve el borde de la caja a la derecha de la foto: gira a la derecha aunque el centro
        # visible quede cerca del frente.
        cortado = decidir("gaseosa", _vista([960, 300, 1000, 700]), _lidar())
        self.assertEqual(cortado["accion"], "girar_derecha")
        self.assertIn("cortado", cortado["motivo"])
        # Con el LiDAR, el rumbo va al centro del objeto que sigue fuera de cuadro.
        con_lidar = decidir("gaseosa", _vista([960, 300, 1000, 700]), _lidar({-35: 600, -45: 610}))
        self.assertEqual(con_lidar["accion"], "girar_derecha")
        # El objeto sigue a -40, pero este paso solo gira 17 para no perderlo de la foto.
        self.assertAlmostEqual(con_lidar["rumbo"], -17.0)
        self.assertAlmostEqual(con_lidar["memoria"]["rumbo"], -23.0)
        self.assertEqual(con_lidar["fuente"], "camara+lidar+borde")
        # Un objeto grande que llena la foto no cuenta como cortado.
        self.assertEqual(decidir("gaseosa", _vista([0, 300, 900, 700]), _lidar({5: 900}))["accion"], "avanzar")

    def test_objeto_bajo_que_el_lidar_no_ve(self):
        cerca = decidir("pelota", _vista([380, 600, 640, 990]), _lidar())
        self.assertEqual(cerca["accion"], "parar")
        self.assertEqual(llegada("avanzar", {"activa": False, "ultimaParada": "Parado al lado del objetivo"},
                                 "Ninguna", 1, False), "seguir")
        self.assertEqual(llegada("avanzar", {"activa": False, "ultimaParada": "Parado al lado del objetivo"},
                                 "Ninguna", 1, True), "seguir")

    def test_sin_objeto_explora_con_esquive(self):
        self.assertEqual(seguir_busqueda("explorar", 1, True, 0), ("explorar", 1, 1))
        self.assertEqual(seguir_busqueda("explorar", 1, False, 2), ("explorar", 1, 3))
        self.assertEqual(seguir_busqueda("avanzar", -1, True, 2), ("avanzar", -1, 0))
        self.assertEqual(seguir_busqueda("girar_derecha", 1, True, 1), ("girar_derecha", -1, 0))
        self.assertEqual(nombre_visto("gaseosa", "soda", [
            {"nombre": "gaseosa", "pistas": ["soda", "coca"]},
        ]), "gaseosa")
        self.assertEqual(nombre_visto("botella", "una botella de agua", [
            {"nombre": "botella", "pistas": ["bottle", "agua"]},
        ]), "botella")

    def test_la_bitacora_guarda_cada_decision_distinta(self):
        lista = []
        anotar(lista, {"estado": "en_marcha", "detalle": "Buscando botella", "lugar": "botella", "accion": "avanzar"})
        anotar(lista, {"estado": "en_marcha", "detalle": "Buscando botella", "lugar": "botella", "accion": "avanzar"})
        anotar(lista, {"estado": "en_marcha", "detalle": "Objetivo confirmado al frente", "lugar": "botella", "accion": "parar"})
        self.assertEqual(len(lista), 2)
        self.assertEqual(lista[1]["accion"], "parar")


class Vision(unittest.TestCase):
    def test_cajas_y_objetivo(self):
        texto = ('```json\n{"objetos":[{"etiqueta":"silla","bbox_2d":[0,100,300,900],"es_objetivo":false},'
                 '{"etiqueta":"gaseosa","bbox_2d":[700,400,800,700],"es_objetivo":true},'
                 '{"etiqueta":"mala","bbox_2d":[1,2,3]}]}\n```')
        visto = extraer(texto)
        self.assertTrue(visto["visible"])
        self.assertEqual(visto["objeto"], "gaseosa")
        self.assertEqual(visto["caja"], [700, 400, 800, 700])
        self.assertNotIn("confianza", visto["objetos"][0])
        self.assertEqual(visto["lado"], "derecha")
        self.assertEqual(len(visto["objetos"]), 2)
        nada = extraer('[{"etiqueta":"mesa","bbox_2d":[100,100,900,900],"es_objetivo":"no"}]')
        self.assertFalse(nada["visible"])
        self.assertEqual(nada["objeto"], "mesa")
        self.assertIsNone(nada["caja"])
        with self.assertRaises(ValueError):
            extraer("no hay json")
        self.assertEqual(extraer('{"objetos":[{"etiqueta":"x","bbox_2d":[1200,-5,900,40],"es_objetivo":true}]}')["caja"],
                         [900, 0, 1000, 40])
        con_nota = extraer('[{"etiqueta":"botella","bbox_2d":[400,200,500,700],"es_objetivo":true,"confianza":0.81}]')
        self.assertEqual(con_nota["objetos"][0]["confianza"], 0.81)
        dudosa = extraer('[{"etiqueta":"botella","bbox_2d":[625,0,867,445],"es_objetivo":true,"confianza":0.15}]')
        self.assertFalse(dudosa["visible"])
        self.assertFalse(dudosa["objetos"][0]["objetivo"])

    def test_el_mapa_no_recuerda_cajas_dudosas(self):
        celdas = [(float(a), 600) for a in range(-30, 31, 5)]
        entorno = {"pose": {"x": 0.0, "y": 0.0, "th": 0.0}, "mapa": [], "paso": 1}
        vista = {"visible": False, "caja": None, "objetos": [
            {"etiqueta": "botella", "caja": [450, 100, 550, 600], "objetivo": False, "confianza": 0.1},
            {"etiqueta": "silla", "caja": [100, 0, 300, 600], "objetivo": False, "confianza": 0.2}]}
        anotar_mapa(entorno, "botella", vista, celdas, 60.0)
        self.assertEqual(entorno["mapa"], [])
        vista["objetos"][0]["objetivo"] = True
        vista["objetos"][0]["confianza"] = 0.9
        anotar_mapa(entorno, "botella", vista, celdas, 60.0)
        self.assertEqual([o["etiqueta"] for o in entorno["mapa"]], ["botella"])

    def test_la_foto_oscura_se_aclara_y_la_clara_no(self):
        try:
            from PIL import Image, ImageStat
        except ImportError:
            self.skipTest("sin Pillow")
        oscura = Image.new("RGB", (64, 48), (10, 10, 10))
        for x in range(20, 40):
            for y in range(10, 40):
                oscura.putpixel((x, y), (30, 40, 35))
        clara, cambio = aclarar(oscura)
        self.assertTrue(cambio)
        self.assertGreater(clara.convert("L").getpixel((30, 25)), 90)   # lo que estaba en 35 se ve
        self.assertEqual(clara.getpixel((0, 0)), (0, 0, 0))   # el negro sigue negro, sin velo gris
        normal = Image.new("RGB", (64, 48), (150, 150, 150))
        self.assertFalse(aclarar(normal)[1])

    def test_camara_en_vivo_detecta_sin_objetivo(self):
        vivo = mensaje("", "Zm90bw==")["messages"][1]["content"][1]["text"]
        self.assertIn("No hay objeto pedido", vivo)
        fondo = extraer('[{"etiqueta":"Pared","bbox_2d":[0,0,900,900]},{"etiqueta":"silla","bbox_2d":[100,100,300,300]}]')
        self.assertEqual([o["etiqueta"] for o in fondo["objetos"]], ["silla"])
        pedido = mensaje("gaseosa", "Zm90bw==", ["soda"])["messages"][1]["content"][1]["text"]
        self.assertIn("gaseosa, soda", pedido)

    def test_detector_rapido(self):
        clases, objetivo = clases_para("Botella")
        self.assertEqual(objetivo, {"bottle"})
        self.assertIn("chair", clases)
        # Fuera del vocabulario: se agregan su nombre y sus pistas, y cualquiera cuenta.
        clases, objetivo = clases_para("termo", ["botella térmica", "thermos"])
        self.assertEqual(objetivo, {"termo", "botella termica", "thermos"})
        self.assertIn("thermos", clases)
        self.assertEqual(clases_para("")[1], set())
        # Cajas en pixeles -> 0..1000; el objetivo con su nombre; lo poco seguro no se muestra.
        visto = armar([([320, 120, 480, 360], "bottle", 0.62), ([0, 0, 200, 480], "chair", 0.8),
                       ([10, 10, 40, 40], "cup", 0.1)], 640, 480, "botella", {"bottle"})
        self.assertTrue(visto["visible"])
        self.assertEqual(visto["caja"], [500, 250, 750, 750])
        self.assertEqual(visto["lado"], "derecha")
        self.assertEqual(sorted(o["etiqueta"] for o in visto["objetos"]), ["botella", "silla"])
        sombra = armar([([100, 100, 180, 200], "bottle", 0.3)], 640, 480, "botella", {"bottle"})
        self.assertFalse(sombra["visible"])
        # Sin objetivo (camara en vivo): solo detecta.
        vivo = armar([([0, 0, 200, 480], "chair", 0.8)], 640, 480)
        self.assertFalse(vivo["visible"])
        self.assertEqual(vivo["objetos"][0]["etiqueta"], "silla")

    def test_reintenta_una_respuesta_rota_pero_no_un_timeout(self):
        respuestas = iter(["sin json", '{"objetos":[{"etiqueta":"gato","bbox_2d":[0,0,500,500],"es_objetivo":true}]}'])
        self.assertTrue(ver(lambda _c: next(respuestas), {})["visible"])
        with self.assertRaises(ValueError):
            ver(lambda _c: "sin json", {})
        llamadas = []

        def lento(_cuerpo):
            llamadas.append(1)
            raise TimeoutError()
        with self.assertRaises(TimeoutError):
            ver(lento, {})
        self.assertEqual(len(llamadas), 1)

    def test_gpu_obligatoria(self):
        self.assertFalse(jpeg_valido("no-es-una-foto"))
        sano, _estado = gpu_exigida_lista(False, "")
        self.assertTrue(sano)
        sano, estado = gpu_exigida_lista(True, "")
        self.assertFalse(sano)
        self.assertFalse(estado["sano"])


class Mision(unittest.TestCase):

    def test_el_vlm_con_duda_necesita_a_yolo(self):
        def vista(caja, confianza):
            return {"visible": True, "caja": caja, "lado": "frente", "objeto": "botella",
                    "objetos": [{"etiqueta": "botella", "caja": caja, "objetivo": True, "confianza": confianza}]}
        pata = vista([412, 0, 625, 714], 0.85)
        sola = fusionar({"visible": False, "objetos": []}, pata)
        self.assertFalse(sola["visible"])
        self.assertFalse(sola["objetos"][0]["objetivo"])
        self.assertTrue(pata["objetos"][0]["objetivo"])   # no toca lo que recibio
        self.assertTrue(fusionar(vista([430, 100, 600, 700], 0.6), pata)["visible"])   # YOLO coincide
        self.assertFalse(fusionar(vista([0, 100, 100, 300], 0.6), pata)["visible"])    # YOLO en otro sitio
        self.assertTrue(fusionar(None, vista([50, 0, 344, 871], 0.98))["visible"])     # muy seguro
        self.assertTrue(fusionar(None, {"visible": True, "caja": [1, 1, 50, 50],
                                        "objetos": [{"objetivo": True, "caja": [1, 1, 50, 50]}]})["visible"])

    def test_el_carro_corta_la_orden_solo(self):
        # Giro de 18 grados hacia la caja: tope por giroscopio, el tiempo es respaldo.
        giro = topes_orden("girar_izquierda", {"accion": "girar_izquierda", "rumbo": 40.0, "segundos": 0.36})
        self.assertEqual(giro["grados"], 22)   # 40 menos lo que el carro se pasa
        self.assertEqual(giro["ms"], 1448)
        corto = topes_orden("girar_izquierda", {"accion": "girar_izquierda", "rumbo": 18.0, "segundos": 0.16})
        self.assertEqual(corto["grados"], 1)   # el giro minimo real ya ronda los 15-20 grados
        barrido = topes_orden("girar_derecha", {"accion": "girar_derecha", "rumbo": None, "segundos": 0.18})
        self.assertEqual(barrido["grados"], 2)
        self.assertEqual(topes_orden("avanzar", {"segundos": 1.2}), {"ms": 1700})
        self.assertEqual(topes_orden("explorar", {"segundos": 1.2}), {})
        self.assertEqual(topes_orden("avanzar", {"accion": "avanzar"}), {})
        self.assertEqual(consulta_mision("girar_izquierda", giro), "accion=girar_izquierda&grados=22&ms=1448")
        self.assertEqual(consulta_mision("avanzar", {"grados": 30, "ms": 1200}), "accion=avanzar&ms=1200")
        self.assertEqual(consulta_mision("avanzar", {"ms": "1;x"}), "accion=avanzar")
        self.assertEqual(consulta_mision("retroceder", None), "accion=retroceder")
        self.assertEqual(llegada("girar_izquierda", {"activa": False, "ultimaParada": "Orden cumplida"},
                                 "Ninguna", 1), "seguir")

    def test_un_si_de_yolo_lo_confirma_el_modelo_grande(self):
        seguro = {"visible": True, "objetos": [{"objetivo": True, "confianza": 0.98}]}
        self.assertTrue(confirmar_con_vlm(seguro, False))
        casi = {"visible": True, "objetos": [{"objetivo": True, "confianza": 0.97}]}
        self.assertTrue(confirmar_con_vlm(casi, False))
        duda = {"visible": True, "objetos": [{"objetivo": True, "confianza": 0.62}]}
        self.assertTrue(confirmar_con_vlm(duda, False))
        nada = {"visible": False, "objetos": []}
        self.assertFalse(confirmar_con_vlm(nada, False))
        self.assertTrue(confirmar_con_vlm(nada, True))
        self.assertTrue(confirmar_con_vlm(None, False))
        bruto = b"\xff\xd8" + b"\x10" * 300 + b"\xff\xd9"
        self.assertEqual(achicar_jpeg(bruto), bruto)

    def test_lidar_cerca_y_pared(self):
        mapa = [2000] * 72
        libre = resumen_lidar({"mapa": mapa, "frente": 0, "radio": 150, "horario": 1, "lidar": 1})
        self.assertTrue(libre["frente_libre"])
        self.assertFalse(libre["cerca"])
        mapa[0] = mapa[1] = 400
        pared = resumen_lidar({"mapa": mapa, "frente": 0, "radio": 150, "horario": 1, "lidar": 1})
        self.assertFalse(pared["frente_libre"])
        self.assertFalse(pared["cerca"])
        mapa[0] = mapa[1] = 200
        cerca = resumen_lidar({"mapa": mapa, "frente": 0, "radio": 150, "horario": 1, "lidar": 1})
        self.assertTrue(cerca["cerca"])
        self.assertEqual(len(cerca["celdas"]), 36)
        self.assertEqual(cerca["radio"], 150)

    def test_llegada_no_reutiliza_la_parada_anterior(self):
        estado = {"activa": 0, "ultimaParada": "Parado al lado del objetivo"}
        self.assertEqual(llegada("explorar", estado, "Parado al lado del objetivo", 1), "seguir")
        estado = {"activa": 0, "ultimaParada": "Parado al lado del objetivo"}
        self.assertEqual(llegada("explorar", estado, "Ninguna", 1, True), "seguir")
        self.assertEqual(llegada("parar", estado, "Ninguna", 0), "llegue")
        self.assertEqual(llegada("explorar", {"activa": 0, "ultimaParada": "ENCODER_RR_SIN_PULSOS"}, "Ninguna", 1), "fallo")

    def test_robot_sin_geometria_no_cuenta_como_listo(self):
        self.assertFalse(robot_util({"version": "1.6", "enlace": 1, "imu": 1, "lidar": 1, "configurada": 0, "permiso": 0}))
        self.assertTrue(robot_util({"version": "1.6", "enlace": 1, "imu": 1, "lidar": 1, "configurada": 1, "permiso": 1}))


class Monitor(unittest.TestCase):
    def test_sin_un_servicio_no_esta_lista(self):
        destinos = [(nombre, "http://" + nombre) for nombre in ("llm", "vlm", "vla", "gpu", "robot")]
        def consultar(url):
            return (503, {"sano": False}) if "vlm" in url else (200, {"sano": True})
        revision = revisar(destinos, consultar)
        self.assertFalse(revision["listo"])
        self.assertEqual(revision["faltan"], ["vlm"])
        self.assertFalse(revisar([("vla", "http://vla")], lambda _url: (0, None))["listo"])
        self.assertTrue(revisar([("vla", "http://vla")], lambda _url: (200, {"sano": True}))["listo"])

    def test_revisa_en_paralelo(self):
        destinos = [(str(i), "http://s" + str(i)) for i in range(6)]
        def lento(_url):
            time.sleep(0.3)
            return 200, {"sano": True}
        inicio = time.monotonic()
        self.assertTrue(revisar(destinos, lento)["listo"])
        self.assertLess(time.monotonic() - inicio, 1.0, "seis chequeos de 0,3 s deben tardar ~0,3 s, no 1,8 s")


class Seguridad(unittest.TestCase):
    def test_el_permiso_vence_y_avisa_una_vez(self):
        ahora = [100.0]
        permiso = Permiso(1.5, reloj=lambda: ahora[0])
        self.assertFalse(permiso.vigente())
        self.assertFalse(permiso.recien_vencido())
        permiso.renovar()
        self.assertTrue(permiso.vigente())
        ahora[0] += 1.0
        self.assertFalse(permiso.recien_vencido())
        ahora[0] += 1.0
        self.assertFalse(permiso.vigente())
        self.assertTrue(permiso.recien_vencido())
        self.assertFalse(permiso.recien_vencido())
        permiso.renovar()
        permiso.soltar()
        self.assertFalse(permiso.vigente())
        self.assertTrue(en_marcha({"activa": 1}))
        self.assertFalse(en_marcha({"activa": 0, "moviendo": 0}))

    def test_el_vigia_para_con_dos_revisiones_malas(self):
        vigia = Vigia()
        self.assertIsNone(vigia.anotar({"listo": True}))
        self.assertIsNone(vigia.anotar({"listo": False, "faltan": ["llm"]}))
        self.assertIsNone(vigia.anotar({"listo": True}))
        self.assertIsNone(vigia.anotar({"listo": False, "faltan": ["llm"]}))
        self.assertEqual(vigia.anotar({"listo": False, "faltan": ["llm"]}), ["llm"])
        otro = Vigia()
        otro.anotar(None)
        self.assertEqual(otro.anotar(None), ["monitor"])

    def test_la_segunda_foto_tiene_que_mirar_al_mismo_sitio(self):
        centro = [450, 400, 550, 700]
        seguidas, previa = confirmaciones(None, 0, True, centro)
        self.assertEqual(seguidas, 1)
        seguidas, previa = confirmaciones(previa, seguidas, True, [520, 400, 680, 700])
        self.assertEqual(seguidas, 2)
        # La caja del borde de arriba no es la del centro: no suma la confirmacion.
        seguidas, _previa = confirmaciones(centro, 1, True, [277, 0, 412, 62])
        self.assertEqual(seguidas, 1)
        self.assertEqual(confirmaciones(centro, 1, False, None)[0], 0)
        self.assertTrue(esperar_otra_foto("avanzar", "camara+lidar", 1, False))
        # Ya giro hacia la botella: el avance siguiente no se queda en otra foto.
        self.assertFalse(esperar_otra_foto("avanzar", "camara+lidar", 1, True))
        # Tras un giro de 20 grados a la izquierda, la misma botella queda mas al centro.
        seguidas, _ = confirmaciones(centro, 1, True, [620, 400, 780, 700], giro=20)
        self.assertEqual(seguidas, 2)
        self.assertFalse(esperar_otra_foto("avanzar", "lidar+memoria", 0, False))
        self.assertTrue(esperar_otra_foto("parar", "lidar+memoria", 0, False))
        self.assertFalse(esperar_otra_foto("parar", "lidar+memoria", 0, True))
        self.assertFalse(esperar_otra_foto("retroceder", "esquive", 0, False))

    def test_la_percepcion_guarda_el_modelo_y_la_confianza(self):
        registro = Registro()
        registro.percibir({"objetivo": "botella", "modelo": "vlm", "fuente": "camara+lidar",
                           "objetos": [{"etiqueta": "botella", "caja": [10, 20, 30, 40],
                                        "objetivo": True, "confianza": 0.42, "basura": 1}]})
        vista = registro.percepcion(False)
        self.assertEqual(vista["modelo"], "vlm")
        self.assertEqual(vista["objetos"][0]["confianza"], 0.42)
        self.assertNotIn("basura", vista["objetos"][0])

    def test_la_bitacora_separa_estado_y_rechaza_campos_ajenos(self):
        registro = Registro()
        registro.publicar({"estado": "en_marcha", "detalle": "Buscando", "otro": 1})
        datos = registro.leer()
        self.assertEqual(datos["estado"], "en_marcha")
        self.assertNotIn("otro", datos)
        self.assertEqual(len(datos["bitacora"]), 1)
        with self.assertRaises(ValueError):
            registro.publicar({"otro": 1})
        registro.reiniciar()
        self.assertEqual(registro.leer()["estado"], "quieto")


if __name__ == "__main__":
    unittest.main()
