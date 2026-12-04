"""Banco del carro virtual: cada orden contra los topes del firmware.

    python3 simulacion/banco.py

Mide holgura, giro pegado, avance contra el cuerpo, tope del giroscopio y llegada.
No abre red, no llama a AWS y no mueve motores.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from simulacion.mision import PATAS_SALON, correr
from simulacion.mundo import RADIO

LLEGADA_MAX = RADIO + 130 + 40 + 40

ESCENAS = (
    ("Al frente", {"botella": (2800, 2000)}, True),
    ("A la izquierda", {"botella": (2600, 2700)}, True),
    ("Detras", {"botella": (400, 2000), "pasos": 60}, True),
    ("Borde de la foto", {"botella": (2600, 2850)}, True),
    ("Pata en el medio", {"botella": (2800, 2000), "patas": ((1800, 2000, 40),)}, False),
    ("Salon con obstaculos", {"botella": (4200, 2600), "pasos": 80, "patas": PATAS_SALON}, False),
)


def revisar(nombre, resultado, debe_llegar):
    """Fallos rompen el contrato del carro. Avisos son limites conocidos del recorrido."""
    fallos, avisos = [], []
    if resultado["choque"]:
        fallos.append("choco")
    if debe_llegar and not resultado["llego"]:
        fallos.append(resultado["detalle"])
    if not debe_llegar and resultado["llego"]:
        fallos.append("llego con la botella a %d mm" % resultado["distancia"])
    cortados = 0
    cuerpo = None
    for i, paso in enumerate(resultado["pasos"], 1):
        accion = paso["accion"]
        if isinstance(paso.get("cuerpo"), int):
            cuerpo = paso["cuerpo"] if cuerpo is None else min(cuerpo, paso["cuerpo"])
        if accion.startswith("girar") and paso.get("pegado"):
            fallos.append("paso %d gira con un eco a menos de radio+60" % i)
        frente = paso.get("frente") or 0
        if accion == "avanzar" and 0 < frente < RADIO:
            fallos.append("paso %d avanza con eco a %d mm, dentro del radio" % (i, frente))
        if accion == "parar" and paso["distancia"] > LLEGADA_MAX:
            fallos.append("paso %d dice llegada a %d mm de la botella" % (i, paso["distancia"]))
        fuente = str(paso.get("fuente") or "")
        if fuente.startswith("camara") and accion.startswith("girar") and paso.get("grados") != 1:
            fallos.append("paso %d gira la botella a la vista con tope %s" % (i, paso.get("grados")))
        if accion == "avanzar" and paso.get("chocar"):
            cortados += 1
    if cortados:
        avisos.append("%d avances que el firmware cortaria por el ancho del cuerpo" % cortados)
    if any(paso["accion"] == "perdida" for paso in resultado["pasos"]):
        avisos.append("la botella salio de la foto a %d mm" % resultado["distancia"])
    if not debe_llegar and not resultado["llego"] and not resultado["choque"]:
        if resultado["detalle"] == "Se acabaron los pasos":
            avisos.append("se quedo a %d mm" % resultado["distancia"])
    return {"nombre": nombre, "llego": resultado["llego"], "distancia": resultado["distancia"],
            "pasos": len(resultado["pasos"]), "cuerpo": cuerpo, "detalle": resultado["detalle"],
            "fallos": fallos, "avisos": avisos}


def evaluar():
    informes = []
    for nombre, kwargs, debe_llegar in ESCENAS:
        botella = kwargs["botella"]
        resto = {k: v for k, v in kwargs.items() if k != "botella"}
        informes.append(revisar(nombre, correr(botella, **resto), debe_llegar))
    return informes


def _linea(informe):
    estado = "llego" if informe["llego"] else "no llego"
    cuerpo = "%4d mm" % informe["cuerpo"] if isinstance(informe["cuerpo"], int) else "     "
    return "%-22s %-8s %3d pasos  cuerpo %s  %5d mm  %s" % (
        informe["nombre"], estado, informe["pasos"], cuerpo, informe["distancia"], informe["detalle"])


def main():
    informes = evaluar()
    fallos = 0
    for informe in informes:
        print(_linea(informe))
        for fallo in informe["fallos"]:
            fallos += 1
            print("    fallo: " + fallo)
        for aviso in informe["avisos"]:
            print("    aviso: " + aviso)
    print("fallos: %d" % fallos)
    return fallos


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
