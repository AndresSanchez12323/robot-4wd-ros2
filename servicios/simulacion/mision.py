"""Recorre una mision con el VLA y el orquestador reales, sobre el carro del plano.

    python3 simulacion/mision.py

No abre red, no llama a AWS y no mueve motores. Si aqui no llega, no va al piso.
"""

import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from orquestador.logica import confirmaciones, esperar_otra_foto, topes_orden
from simulacion.mundo import RADIO, RADIO_BOTELLA, Mundo
from vla.logica import MARGEN_LLEGADA, decidir


def correr(botella, pasos=40, patas=(), **pose):
    """Devuelve el relato. llego es True solo si paro junto a la botella, sin chocar."""
    mundo = Mundo(botella, patas=patas, **pose)
    memoria = None
    seguidas, caja_previa, meta_fija, giro_hecho = 0, None, False, 0.0
    vista = False
    origen = {"x": round(mundo.x), "y": round(mundo.y), "th": round(mundo.th, 1)}
    relato = []
    for _paso in range(pasos):
        vision = mundo.ver()
        if vision["visible"]:
            vista = True
        elif vista:
            relato.append({"accion": "perdida", "distancia": int(mundo.distancia_botella()),
                           "x": round(mundo.x), "y": round(mundo.y), "th": round(mundo.th, 1)})
            return _cierre(False, mundo, relato, "La botella salio de la foto", origen)
        seguidas, caja_previa = confirmaciones(
            caja_previa, seguidas, vision["visible"], vision.get("caja"), giro=giro_hecho)
        giro_hecho = 0.0
        pose_antes = _pose(memoria)
        decision = decidir("botella", vision, mundo.lidar(), memoria)
        memoria = decision.get("memoria")
        if esperar_otra_foto(decision["accion"], decision.get("fuente"), seguidas, meta_fija):
            _restaurar(memoria, pose_antes)
            relato.append({"accion": "espera", "motivo": decision.get("motivo", ""),
                           "distancia": int(mundo.distancia_botella()),
                           "x": round(mundo.x), "y": round(mundo.y), "th": round(mundo.th, 1)})
            continue
        if str(decision.get("fuente") or "").startswith("camara") and (
                seguidas >= 2 or str(decision.get("accion") or "").startswith("girar")):
            meta_fija = True
        accion = decision["accion"]
        topes = topes_orden(accion, decision)
        relato.append({"accion": accion, "motivo": decision.get("motivo", ""),
                       "fuente": decision.get("fuente", ""),
                       "distancia": int(mundo.distancia_botella()),
                       "grados": topes.get("grados"), "ms": topes.get("ms"),
                       "x": round(mundo.x), "y": round(mundo.y), "th": round(mundo.th, 1),
                       **mundo.limites()})
        if accion == "parar":
            cerca = mundo.distancia_botella() <= RADIO + MARGEN_LLEGADA + RADIO_BOTELLA + 40
            return _cierre(cerca and not mundo.choque, mundo, relato,
                           decision.get("motivo", "") if cerca else "Paro lejos de la botella", origen)
        mundo.aplicar(accion, decision)
        relato[-1].update(x=round(mundo.x), y=round(mundo.y), th=round(mundo.th, 1))
        if mundo.choque:
            return _cierre(False, mundo, relato, "Choco", origen)
        if accion.startswith("girar_") and isinstance(decision.get("rumbo"), (int, float)):
            giro_hecho = float(decision["rumbo"])
    return _cierre(False, mundo, relato, "Se acabaron los pasos", origen)


def _pose(memoria):
    entorno = memoria.get("entorno") if isinstance(memoria, dict) else None
    pose = entorno.get("pose") if isinstance(entorno, dict) else None
    return copy.deepcopy(pose) if isinstance(pose, dict) else None


def _restaurar(memoria, pose):
    entorno = memoria.get("entorno") if isinstance(memoria, dict) else None
    if isinstance(entorno, dict) and pose is not None:
        entorno["pose"] = pose


def _cierre(llego, mundo, relato, detalle, origen):
    return {"llego": llego, "choque": mundo.choque, "detalle": detalle,
            "distancia": int(mundo.distancia_botella()), "origen": origen, "pasos": relato,
            "sala": {"ancho": mundo.ancho, "alto": mundo.alto,
                     "botella": [mundo.botella[0], mundo.botella[1]],
                     "patas": [[p[0], p[1], p[2]] for p in mundo.patas]}}


def _imprimir(titulo, resultado):
    print(titulo + ": " + ("llego" if resultado["llego"] else "no llego")
          + " a %d mm (%s)" % (resultado["distancia"], resultado["detalle"]))
    for i, paso in enumerate(resultado["pasos"], 1):
        print("  %2d  %-16s %5d mm  %s" % (i, paso["accion"], paso["distancia"], paso.get("motivo", "")))


# Mesa en el medio, sillas a los lados y patas cerca de la botella. El hueco entre patas
# es mas angosto que el carro, asi que el frente directo no sirve.
PATAS_SALON = (
    (2000, 1750, 40), (2450, 1750, 40), (2000, 2250, 40), (2450, 2250, 40),
    (1500, 1550, 45), (1650, 2500, 45),
    (2900, 1450, 50), (3250, 1600, 45), (3550, 1750, 40),
    (3100, 2550, 50), (3600, 2400, 40), (3950, 2850, 45),
    (1800, 3100, 40), (2700, 3200, 45),
)


if __name__ == "__main__":
    _imprimir("Al frente", correr((2800, 2000)))
    _imprimir("A la izquierda", correr((2600, 2700)))
    _imprimir("Detras", correr((400, 2000), pasos=60))
    _imprimir("Borde de la foto", correr((2600, 2850)))
    _imprimir("Pata en el medio", correr((2800, 2000), patas=((1800, 2000, 40),)))
    _imprimir("Salon con obstaculos", correr((4200, 2600), pasos=80, patas=PATAS_SALON))
