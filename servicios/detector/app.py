"""Servicio detector: YOLO-World en la GPU. Unos milisegundos por foto (el VLM tarda segundos).

POST /detectar {"imagen": jpeg_base64, "objetivo": "botella" (opcional), "pistas": [...]}
GET  /salud
"""

import base64
import os
import sys
import threading
import time
import traceback

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from comun.servicio import Base, leer_json, responder, servir, token_valido
from detector.logica import armar, clases_para

TOKEN = os.environ.get("TOKEN", "")
PUERTO = int(os.environ.get("PUERTO", "8080"))
PESOS = os.environ.get("DETECTOR_PESOS", "/app/pesos/yolov8s-worldv2.pt")
TAMANO = int(os.environ.get("DETECTOR_TAMANO", "640"))
EXIGIR_GPU = os.environ.get("EXIGIR_GPU", "1") == "1"

estado = {"modelo": None, "dispositivo": "", "error": "cargando", "clases": None, "ms": 0.0}
candado = threading.Lock()


def _cargar():
    try:
        import torch
        from ultralytics import YOLO
        cuda = torch.cuda.is_available()
        if EXIGIR_GPU and not cuda:
            estado["error"] = "sin GPU"
            return
        modelo = YOLO(PESOS)
        dispositivo = "cuda:0" if cuda else "cpu"
        clases, _ = clases_para(None)
        modelo.set_classes(clases)
        modelo.to(dispositivo)
        # Primera pasada en vacio: la siguiente ya sale con la GPU caliente.
        import numpy as np
        modelo.predict(np.zeros((480, 640, 3), dtype=np.uint8), imgsz=TAMANO, verbose=False, device=dispositivo)
        estado.update(modelo=modelo, clases=tuple(clases), error="",
                      dispositivo=torch.cuda.get_device_name(0) if cuda else "cpu")
        print("detector: listo en", estado["dispositivo"], flush=True)
    except Exception as exc:  # noqa: BLE001 - se informa por /salud
        estado["error"] = "no cargo: " + type(exc).__name__
        traceback.print_exc()


def _imagen(codificado):
    if not isinstance(codificado, str) or not 100 <= len(codificado) <= 1_800_000:
        raise ValueError("imagen")
    datos = base64.b64decode(codificado, validate=True)
    if not datos.startswith(b"\xff\xd8"):
        raise ValueError("imagen")
    import cv2
    import numpy as np
    foto = cv2.imdecode(np.frombuffer(datos, dtype=np.uint8), cv2.IMREAD_COLOR)
    if foto is None:
        raise ValueError("imagen")
    return foto


def detectar(foto, objetivo, pistas):
    clases, clases_objetivo = clases_para(objetivo, pistas)
    modelo = estado["modelo"]
    with candado:
        # Cambiar el vocabulario cuesta un poco: solo si el objetivo no estaba.
        if tuple(clases) != estado["clases"]:
            modelo.set_classes(clases)
            estado["clases"] = tuple(clases)
        inicio = time.perf_counter()
        resultado = modelo.predict(foto, imgsz=TAMANO, conf=0.1, iou=0.5, verbose=False,
                                   half=estado["dispositivo"] != "cpu")[0]
        estado["ms"] = round((time.perf_counter() - inicio) * 1000, 1)
        nombres = resultado.names
        detecciones = [(caja.tolist(), nombres[int(clase)], float(confianza)) for caja, clase, confianza in
                       zip(resultado.boxes.xyxy.cpu(), resultado.boxes.cls.cpu(), resultado.boxes.conf.cpu())]
    alto, ancho = foto.shape[:2]
    return armar(detecciones, ancho, alto, objetivo, clases_objetivo)


class Detector(Base):
    def do_GET(self):
        if self.ruta() != "/salud":
            self.rechazar(404, "ruta")
            return
        sano = estado["modelo"] is not None
        responder(self, 200 if sano else 503, {
            "servicio": "detector", "sano": sano, "dispositivo": estado["dispositivo"], "ms": estado["ms"],
            "detalle": ("YOLO-World en %s (%.0f ms)" % (estado["dispositivo"], estado["ms"])) if sano else estado["error"],
        })

    def do_POST(self):
        if self.ruta() != "/detectar":
            self.rechazar(404, "ruta")
            return
        if not token_valido(self, TOKEN):
            self.rechazar(401, "token")
            return
        if estado["modelo"] is None:
            self.rechazar(503, estado["error"] or "cargando")
            return
        try:
            datos = leer_json(self, 2_000_000)
            objetivo = datos.get("objetivo") or ""
            if not isinstance(objetivo, str) or len(objetivo) > 40:
                raise ValueError("objetivo")
            foto = _imagen(datos.get("imagen"))
        except ValueError as exc:
            self.rechazar(400, str(exc))
            return
        try:
            visto = detectar(foto, objetivo.strip(), datos.get("pistas"))
        except Exception as exc:  # noqa: BLE001 - un fallo del modelo no tumba el servicio
            print("detector: fallo", type(exc).__name__, exc, file=sys.stderr, flush=True)
            self.rechazar(503, "el detector fallo")
            return
        responder(self, 200, {"servicio": "detector", "sano": True, "ms": estado["ms"], **visto})


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("Falta TOKEN")
    threading.Thread(target=_cargar, daemon=True).start()
    servir(Detector, PUERTO)
