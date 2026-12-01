"""Decide una accion fusionando la caja de la camara, el LiDAR y la memoria del ultimo avistamiento.

Convencion: angulos en grados relativos al frente del carro, positivos hacia la izquierda
(igual que el LiDAR configurado en el S3). La caja viene en escala 0-1000 de la foto.

1. Camara: el centro de la caja da el rumbo = (0,5 - cx) * campo_de_vision.
2. LiDAR: la distancia real al objeto es el eco mas cercano dentro del ancho angular de la caja.
3. Borde: si el objetivo sale cortado por un lado de la foto, su centro real esta mas alla.
   El rumbo se corrige con el objeto del LiDAR que continua fuera de cuadro (o con el borde).
4. Memoria: si la camara pierde el objeto (muy cerca o fuera de cuadro), se sigue el ultimo
   rumbo mientras el LiDAR confirme que en ese angulo sigue habiendo algo a la distancia esperada.
5. Busqueda: si no se ve nada, el carro no avanza a ciegas. Agrupa los ecos del LiDAR en
   objetos, gira hacia el mas cercano que la camara aun no reviso y, si no queda ninguno,
   barre en un solo sentido. Tras una vuelta completa sin verlo, avanza a otra zona.
"""

import math

ACCIONES = ("explorar", "avanzar", "girar_izquierda", "girar_derecha", "parar")
ECO_PROPIO = 80
TOLERANCIA_GRADOS = 12.0
MARGEN_LLEGADA = 140      # mm por encima del radio del carro
GRADOS_POR_SEGUNDO = 110.0
PASOS_MEMORIA = 3
BORDE = 25                # una caja a menos de 25/1000 del lado esta cortada
ALCANCE_OBJETOS = 2500    # mm: mas lejos el LiDAR mide paredes, no objetos
OBJETO_MAX_GRADOS = 70    # un grupo mas ancho es una pared
SALTO_MIN = 200           # mm de diferencia que separan dos objetos vecinos
PASO_BARRIDO = 55.0       # un poco menos que el campo de la camara: las fotos se solapan
VUELTA = 360.0


def rumbo_de(caja, campo):
    centro = (caja[0] + caja[2]) / 2000.0
    return round((0.5 - centro) * campo, 1)


def ancho_de(caja, campo):
    return (caja[2] - caja[0]) / 1000.0 * campo


def _diferencia(a, b):
    d = (a - b + 180.0) % 360.0 - 180.0
    return abs(d)


def _normal(a):
    return round((a + 180.0) % 360.0 - 180.0, 1)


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


def objetos_lidar(celdas):
    """Agrupa ecos vecinos a distancia parecida. Cada grupo: angulo central, distancia minima,
    ancho angular y ancho estimado en mm. Los grupos muy anchos (paredes) no cuentan."""
    puntos = sorted((float(a), int(d)) for a, d in celdas if ECO_PROPIO <= d <= ALCANCE_OBJETOS)
    if not puntos:
        return []
    angulos = sorted({float(a) for a, _d in celdas})
    paso = min((b - a for a, b in zip(angulos, angulos[1:]) if b > a), default=10.0)

    def unido(a, b):
        """b sigue a a (en sentido creciente, dando la vuelta) y esta a distancia parecida."""
        return 0 < (b[0] - a[0]) % 360.0 <= paso * 1.6 and \
            abs(a[1] - b[1]) <= max(SALTO_MIN, 0.25 * min(a[1], b[1]))

    grupos = [[puntos[0]]]
    for punto in puntos[1:]:
        if unido(grupos[-1][-1], punto):
            grupos[-1].append(punto)
        else:
            grupos.append([punto])
    # El circulo da la vuelta: el ultimo grupo puede seguir en el primero.
    if len(grupos) > 1 and unido(grupos[-1][-1], grupos[0][0]):
        grupos[0] = grupos.pop() + grupos[0]
    salida = []
    for grupo in grupos:
        inicio = grupo[0][0]
        relativos = [(_normal(a - inicio) % 360.0) for a, _d in grupo]
        abierto = max(relativos) + paso
        if abierto > OBJETO_MAX_GRADOS:
            continue
        cercano = min(d for _a, d in grupo)
        centro = _normal(inicio + max(relativos) / 2.0)
        ancho_mm = int(2 * cercano * math.tan(math.radians(abierto / 2.0)))
        salida.append({"angulo": centro, "distancia": cercano, "grados": round(abierto, 1),
                       "ancho": ancho_mm, "desde": _normal(inicio - paso / 2.0),
                       "hasta": _normal(inicio + max(relativos) + paso / 2.0)})
    return salida


def _contiene(objeto, angulo):
    """True si angulo cae dentro del arco [desde, hasta] del objeto (positivo a la izquierda)."""
    return (_normal(angulo - objeto["desde"]) % 360.0) <= (_normal(objeto["hasta"] - objeto["desde"]) % 360.0)


def _corte(caja):
    """'izquierda'/'derecha' si la caja toca un lado de la foto (el objeto sigue fuera de cuadro)."""
    if caja[2] - caja[0] > 600:
        return ""
    if caja[0] <= BORDE:
        return "izquierda"
    if caja[2] >= 1000 - BORDE:
        return "derecha"
    return ""


def _rumbo_cortado(caja, corte, objetos, campo):
    """Corrige el rumbo de un objetivo cortado. Primero busca el objeto del LiDAR que sigue fuera
    de cuadro por ese lado; si no hay, apunta al borde de la foto para que entre en la siguiente."""
    rumbo = rumbo_de(caja, campo)
    borde = campo / 2.0 if corte == "izquierda" else -campo / 2.0
    for objeto in objetos:
        if _contiene(objeto, borde) or _contiene(objeto, rumbo):
            fuera = objeto["hasta"] if corte == "izquierda" else objeto["desde"]
            if (corte == "izquierda" and fuera > borde) or (corte == "derecha" and fuera < borde):
                return objeto["angulo"], "lidar"
    return round(borde * 0.9, 1), "borde"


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


def _lado(rumbo):
    return "izquierda" if rumbo > 0 else "derecha"


def _buscar(destino, objetos, memoria, campo):
    """Sin objetivo a la vista: gira hacia un objeto del LiDAR sin revisar o barre en un sentido."""
    previa = memoria.get("busqueda") if isinstance(memoria, dict) else None
    previa = previa if isinstance(previa, dict) else {}
    girado = previa.get("girado") if isinstance(previa.get("girado"), (int, float)) else 0.0
    sentido = previa.get("sentido") if previa.get("sentido") in (1, -1) else None
    if sentido is None and isinstance(memoria, dict) and isinstance(memoria.get("rumbo"), (int, float)):
        sentido = 1 if memoria["rumbo"] >= 0 else -1   # se perdio por ese lado: se busca por ahi
    sentido = sentido or 1
    revisados = [float(a) for a in previa.get("revisados", []) if isinstance(a, (int, float))][-12:]
    revisados.append(0.0)  # lo que la camara acaba de mirar
    mitad = campo / 2.0
    pendientes = [o for o in objetos if all(_diferencia(o["angulo"], r) > mitad for r in revisados)]

    if girado >= VUELTA:
        return _resultado("explorar", "Di una vuelta sin ver %s; avanzo a otra zona" % destino,
                          fuente="exploracion")
    if pendientes:
        objeto = min(pendientes, key=lambda o: (abs(o["angulo"]), o["distancia"]))
        rumbo = objeto["angulo"]
        motivo = "Busco %s: el LiDAR ve algo a la %s (%.0f grados, %d cm); giro a mirarlo" % (
            destino, _lado(rumbo), abs(rumbo), objeto["distancia"] / 10)
        fuente, distancia = "lidar", objeto["distancia"]
    else:
        rumbo = sentido * PASO_BARRIDO
        motivo = "Busco %s: giro a la %s para revisar otra parte" % (destino, _lado(rumbo))
        fuente, distancia = "barrido", 0
    accion, segundos, giro = _giro(rumbo)
    firmado = giro if rumbo > 0 else -giro
    nueva = {"busqueda": {"girado": round(girado + giro, 1), "sentido": sentido,
                          "revisados": [_normal(r - firmado) for r in revisados]}}
    return _resultado(accion, motivo, rumbo, distancia, fuente, segundos, nueva)


def decidir(destino, vision, lidar, memoria=None, campo=60.0):
    if not isinstance(vision, dict) or not isinstance(lidar, dict):
        raise ValueError("entrada")
    if lidar.get("falla"):
        return _resultado("parar", "Sin datos del LiDAR")
    if not isinstance(vision.get("visible"), bool):
        raise ValueError("vision")
    celdas = _celdas(lidar)
    objetos = objetos_lidar(celdas)
    radio = lidar.get("radio") if isinstance(lidar.get("radio"), int) else 150
    llegada = radio + MARGEN_LLEGADA
    caja = vision.get("caja")
    visible = vision["visible"] and isinstance(caja, list) and len(caja) == 4

    if visible:
        corte = _corte(caja)
        if corte:
            rumbo, por = _rumbo_cortado(caja, corte, objetos, campo)
        else:
            rumbo, por = rumbo_de(caja, campo), ""
        distancia = distancia_en(celdas, rumbo, ancho_de(caja, campo) / 2 + 4)
        fuente = "camara+lidar" if distancia else "camara"
        nueva = {"rumbo": rumbo, "distancia": distancia, "pasos": 0}
        if corte and abs(rumbo) > TOLERANCIA_GRADOS:
            accion, segundos, girado = _giro(rumbo)
            nueva["rumbo"] = round(rumbo - girado if rumbo > 0 else rumbo + girado, 1)
            detalle = "el LiDAR lo sigue fuera de cuadro" if por == "lidar" else "giro hacia ese borde"
            return _resultado(accion, "%s sale cortado a la %s de la foto; %s" % (destino, corte, detalle),
                              rumbo, distancia, fuente + "+borde", segundos, nueva)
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
        return _resultado(accion, "Objetivo a la %s (%.0f grados)" % (_lado(rumbo), abs(rumbo)),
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
    return _buscar(destino, objetos, memoria, campo)
