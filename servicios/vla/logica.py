"""Decide una accion fusionando la caja de la camara, el LiDAR y la memoria del ultimo avistamiento.

Convencion: angulos en grados relativos al frente del carro, positivos hacia la izquierda
(igual que el LiDAR configurado en el S3). La caja viene en escala 0-1000 de la foto.

1. Camara: el centro de la caja da el rumbo = (0,5 - cx) * campo_de_vision.
2. LiDAR: la distancia real al objeto es el eco mas cercano dentro del ancho angular de la caja.
3. Memoria: si la camara pierde el objeto (muy cerca o fuera de cuadro), se sigue el ultimo
   rumbo mientras el LiDAR confirme que en ese angulo sigue habiendo algo a la distancia esperada.
"""

ACCIONES = ("explorar", "avanzar", "girar_izquierda", "girar_derecha", "parar")
ECO_PROPIO = 80
TOLERANCIA_GRADOS = 12.0
MARGEN_LLEGADA = 140      # mm por encima del radio del carro
GRADOS_POR_SEGUNDO = 110.0
PASOS_MEMORIA = 3


def rumbo_de(caja, campo):
    centro = (caja[0] + caja[2]) / 2000.0
    return round((0.5 - centro) * campo, 1)


def ancho_de(caja, campo):
    return (caja[2] - caja[0]) / 1000.0 * campo


def _diferencia(a, b):
    d = (a - b + 180.0) % 360.0 - 180.0
    return abs(d)


def distancia_en(celdas, rumbo, semiancho):
    """Eco mas cercano en [rumbo - semiancho, rumbo + semiancho]. 0 si no hay eco."""
    semiancho = max(6.0, min(25.0, semiancho))
    cercanas = [int(d) for angulo, d in celdas
                if isinstance(d, (int, float)) and d >= ECO_PROPIO and _diferencia(angulo, rumbo) <= semiancho]
    return min(cercanas) if cercanas else 0


def _celdas(lidar):
    celdas = lidar.get("celdas")
    if not isinstance(celdas, list):
        return []
    return [c for c in celdas if isinstance(c, (list, tuple)) and len(c) == 2
            and all(isinstance(v, (int, float)) for v in c)]


def _giro(rumbo):
    segundos = max(0.15, min(0.6, abs(rumbo) / GRADOS_POR_SEGUNDO))
    girado = min(abs(rumbo), segundos * GRADOS_POR_SEGUNDO)
    return ("girar_izquierda" if rumbo > 0 else "girar_derecha"), round(segundos, 2), girado


def _cerca_por_camara(caja):
    """Objetos bajos que el LiDAR no alcanza: caja grande y pegada al borde de abajo."""
    return caja[3] >= 920 and (caja[2] - caja[0]) * (caja[3] - caja[1]) >= 90_000


def _resultado(accion, motivo, rumbo=None, distancia=0, fuente="", segundos=None, memoria=None):
    salida = {"accion": accion, "motivo": motivo, "rumbo": rumbo, "distancia": int(distancia or 0),
              "fuente": fuente, "memoria": memoria}
    if segundos is not None:
        salida["segundos"] = segundos
    return salida


def decidir(destino, vision, lidar, memoria=None, campo=60.0):
    if not isinstance(vision, dict) or not isinstance(lidar, dict):
        raise ValueError("entrada")
    if lidar.get("falla"):
        return _resultado("parar", "Sin datos del LiDAR")
    if not isinstance(vision.get("visible"), bool):
        raise ValueError("vision")
    celdas = _celdas(lidar)
    radio = lidar.get("radio") if isinstance(lidar.get("radio"), int) else 150
    llegada = radio + MARGEN_LLEGADA
    caja = vision.get("caja")
    visible = vision["visible"] and isinstance(caja, list) and len(caja) == 4

    if visible:
        rumbo = rumbo_de(caja, campo)
        distancia = distancia_en(celdas, rumbo, ancho_de(caja, campo) / 2 + 4)
        fuente = "camara+lidar" if distancia else "camara"
        nueva = {"rumbo": rumbo, "distancia": distancia, "pasos": 0}
        if abs(rumbo) <= TOLERANCIA_GRADOS:
            if distancia and distancia <= llegada:
                return _resultado("parar", "Llegue: %s al frente a %d mm" % (destino, distancia),
                                  rumbo, distancia, fuente)
            if _cerca_por_camara(caja):
                # Objeto bajo: el LiDAR puede estar midiendo la pared de atras.
                return _resultado("parar", "Llegue: %s ocupa el frente de la foto" % destino,
                                  rumbo, 0, "camara")
            texto = "%s al frente%s" % (destino, ", a %d mm" % distancia if distancia else "")
            return _resultado("avanzar", "Objetivo confirmado: " + texto, rumbo, distancia, fuente, memoria=nueva)
        accion, segundos, girado = _giro(rumbo)
        nueva["rumbo"] = round(rumbo - girado if rumbo > 0 else rumbo + girado, 1)
        lado = "izquierda" if rumbo > 0 else "derecha"
        return _resultado(accion, "Objetivo a la %s (%.0f grados)" % (lado, abs(rumbo)),
                          rumbo, distancia, fuente, segundos, nueva)

    if isinstance(memoria, dict) and isinstance(memoria.get("rumbo"), (int, float)) \
            and isinstance(memoria.get("pasos"), int) and memoria["pasos"] < PASOS_MEMORIA:
        rumbo = float(memoria["rumbo"])
        esperada = memoria.get("distancia") if isinstance(memoria.get("distancia"), int) else 0
        distancia = distancia_en(celdas, rumbo, 12)
        nueva = {"rumbo": rumbo, "distancia": distancia or esperada, "pasos": memoria["pasos"] + 1}
        sigue_ahi = bool(distancia) and (not esperada or distancia <= esperada * 1.3 + 100)
        if abs(rumbo) <= TOLERANCIA_GRADOS and sigue_ahi:
            if distancia <= llegada:
                return _resultado("parar", "Llegue: el LiDAR siente %s a %d mm" % (destino, distancia),
                                  rumbo, distancia, "lidar+memoria")
            return _resultado("avanzar", "La camara lo perdio; el LiDAR lo sigue a %d mm" % distancia,
                              rumbo, distancia, "lidar+memoria", memoria=nueva)
        if abs(rumbo) > TOLERANCIA_GRADOS:
            accion, segundos, girado = _giro(rumbo)
            nueva["rumbo"] = round(rumbo - girado if rumbo > 0 else rumbo + girado, 1)
            return _resultado(accion, "Vuelvo hacia donde vi %s" % destino, rumbo, distancia,
                              "memoria", segundos, nueva)
    return _resultado("explorar", "Buscando " + str(destino), fuente="exploracion")
