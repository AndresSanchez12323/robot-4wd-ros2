"""Carro en un plano: mismas ordenes, LiDAR por rayos y camara por geometria.

No llama al modelo de vision. Si la botella entra en el campo de 60 grados, la foto
la marca: asi se prueba el recorrido, no si Qwen la reconoceria en el salon.
"""

import math

from orquestador.logica import topes_orden

CAMPO = 60.0
RADIO = 150
RADIO_BOTELLA = 40
ALCANCE = 6000
PASO_RAYO = 1.0


def _normal(grados):
    return (grados + 180.0) % 360.0 - 180.0


def _giro_real(magnitud, segundos):
    """El giroscopio corta antes y la inercia completa el paso. Tope 1 sale cerca de 19 grados."""
    pedido = min(float(magnitud), max(float(segundos or 0.15), 0.15) * 110.0)
    tope = max(1, int(round(pedido)) - 18)
    return tope + 18


class Mundo:
    def __init__(self, botella, x=1000.0, y=2000.0, th=0.0, ancho=5000.0, alto=4000.0, patas=()):
        self.botella = (float(botella[0]), float(botella[1]))
        self.patas = [(float(p[0]), float(p[1]), float(p[2])) for p in patas]
        self.x, self.y, self.th = float(x), float(y), float(th)
        self.ancho, self.alto = float(ancho), float(alto)
        self.choque = False

    def distancia_botella(self):
        bx, by = self.botella
        return math.hypot(bx - self.x, by - self.y)

    def _rumbo_botella(self):
        bx, by = self.botella
        return _normal(math.degrees(math.atan2(by - self.y, bx - self.x)) - self.th)

    def _circulo(self, dx, dy, cx, cy, radio):
        ox, oy = self.x - cx, self.y - cy
        b = ox * dx + oy * dy
        disco = b * b - (ox * ox + oy * oy - radio * radio)
        if disco < 0.0:
            return None
        t = -b - math.sqrt(disco)
        return t if t > 1.0 else None

    def _rayo(self, absoluto, con_botella=True):
        rad = math.radians(absoluto)
        dx, dy = math.cos(rad), math.sin(rad)
        mejor = ALCANCE
        for x1, y1, x2, y2 in (
                (0, 0, self.ancho, 0), (self.ancho, 0, self.ancho, self.alto),
                (self.ancho, self.alto, 0, self.alto), (0, self.alto, 0, 0)):
            rx, ry = x2 - x1, y2 - y1
            den = dx * ry - dy * rx
            if abs(den) < 1e-9:
                continue
            t = ((x1 - self.x) * ry - (y1 - self.y) * rx) / den
            u = ((x1 - self.x) * dy - (y1 - self.y) * dx) / den
            if t > 1.0 and 0.0 <= u <= 1.0:
                mejor = min(mejor, t)
        if con_botella:
            t = self._circulo(dx, dy, self.botella[0], self.botella[1], RADIO_BOTELLA)
            if t is not None:
                mejor = min(mejor, t)
        for cx, cy, radio in self.patas:
            t = self._circulo(dx, dy, cx, cy, radio)
            if t is not None:
                mejor = min(mejor, t)
        return mejor

    def lidar(self):
        celdas = []
        for centro in range(-175, 180, 10):
            distancias = [self._rayo(self.th + centro + delta) for delta in range(-5, 5)]
            celdas.append([float(centro), int(min(distancias))])
        frente = [d for angulo, d in celdas if abs(angulo) <= 30 and d < RADIO + 100]
        return {"falla": False, "radio": RADIO, "celdas": celdas,
                "frente_libre": not frente, "cerca": bool(frente)}

    def ver(self):
        dist = self.distancia_botella()
        rumbo = self._rumbo_botella()
        if dist <= RADIO_BOTELLA:
            return {"visible": False, "objeto": "botella", "caja": None}
        # Una pata delante tapa la botella: el rayo sin contarla llega antes.
        if self._rayo(self.th + rumbo, con_botella=False) < dist - RADIO_BOTELLA - 30:
            return {"visible": False, "objeto": "botella", "caja": None}
        medio = math.degrees(math.atan2(RADIO_BOTELLA, dist))
        if abs(rumbo) - medio > CAMPO / 2.0:
            return {"visible": False, "objeto": "botella", "caja": None}
        centro = 500.0 - (rumbo / CAMPO) * 1000.0
        mitad = (medio / CAMPO) * 1000.0
        alto = min(800.0, 220.0 + 90000.0 / dist)
        x1 = max(0, int(round(centro - mitad)))
        x2 = min(1000, int(round(centro + mitad)))
        y1 = max(0, int(round(500 - alto / 2)))
        y2 = min(900, int(round(500 + alto / 2)))
        if x2 - x1 < 8:
            return {"visible": False, "objeto": "botella", "caja": None}
        return {"visible": True, "objeto": "botella", "caja": [x1, y1, x2, y2]}

    def limites(self):
        """Lo que el firmware miraria en este barrido: holgura, eco en el cuerpo y giro pegado."""
        celdas = self.lidar()["celdas"]
        return {"holgura": int(self._holgura(celdas)), "cuerpo": int(self._cuerpo()),
                "frente": self._eco_cuerpo(celdas), "chocar": self._va_a_chocar(celdas),
                "pegado": self._eco_cerca(celdas)}

    def _eco_cuerpo(self, celdas):
        menor = None
        for angulo, d in celdas:
            if d < 80:
                continue
            rad = math.radians(angulo)
            if math.cos(rad) <= 0.0 or abs(d * math.sin(rad)) > RADIO:
                continue
            menor = d if menor is None else min(menor, d)
        return int(menor or 0)

    def _va_a_chocar(self, celdas):
        limite = RADIO + 80
        for angulo, d in celdas:
            if d < 80:
                continue
            rad = math.radians(angulo)
            x = math.cos(rad)
            if x <= 0.0:
                continue
            if abs(d * math.sin(rad)) <= RADIO and d * x < limite:
                return True
        return False

    def _eco_cerca(self, celdas):
        limite = RADIO + 60
        return any(80 <= d < limite and abs(angulo) <= 100 for angulo, d in celdas)

    def _cuerpo(self):
        huecos = [self.x - RADIO, self.y - RADIO, self.ancho - self.x - RADIO, self.alto - self.y - RADIO,
                  self.distancia_botella() - RADIO - RADIO_BOTELLA]
        huecos.extend(math.hypot(cx - self.x, cy - self.y) - RADIO - radio for cx, cy, radio in self.patas)
        return min(huecos)

    def _holgura(self, celdas=None):
        celdas = self.lidar()["celdas"] if celdas is None else celdas
        libres = [d - RADIO - 80 for angulo, d in celdas if abs(angulo) <= 25 and d > 80]
        return max(0.0, min(libres) if libres else 0.0)

    def aplicar(self, accion, decision):
        segundos = decision.get("segundos") if isinstance(decision.get("segundos"), (int, float)) else 0.4
        if accion.startswith("girar_"):
            rumbo = decision.get("rumbo")
            if isinstance(rumbo, (int, float)) and rumbo:
                magnitud, signo = abs(rumbo), (1 if rumbo > 0 else -1)
            else:
                magnitud, signo = segundos * 110.0, (1 if accion == "girar_izquierda" else -1)
            if decision.get("giro_visual"):
                # Giro corto: aproximación de coasting con PWM reducido y reporte más rápido.
                giro = topes_orden(accion, decision)["grados"] + 4
            else:
                giro = _giro_real(magnitud, segundos)
            self.th = _normal(self.th + signo * giro)
            return
        if accion == "retroceder":
            paso = -min(300.0 * 0.7 * segundos, self._holgura_atras())
        elif accion in ("avanzar", "explorar"):
            paso = min(300.0 * float(segundos), self._holgura())
        else:
            return
        rad = math.radians(self.th)
        self.x += paso * math.cos(rad)
        self.y += paso * math.sin(rad)
        self.choque = (self.x < RADIO or self.y < RADIO or self.x > self.ancho - RADIO
                       or self.y > self.alto - RADIO
                       or self.distancia_botella() < RADIO + RADIO_BOTELLA - 20
                       or any(math.hypot(cx - self.x, cy - self.y) < RADIO + radio - 20
                              for cx, cy, radio in self.patas))

    def _holgura_atras(self):
        libres = [d - RADIO - 80 for angulo, d in self.lidar()["celdas"]
                  if abs(angulo) >= 150 and d > 80]
        return max(0.0, min(libres) if libres else 400.0)
