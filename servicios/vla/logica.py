"""Decide una accion fusionando la caja de la camara, el LiDAR y la memoria del ultimo avistamiento.

Convencion: angulos en grados relativos al frente del carro, positivos hacia la izquierda
(igual que el LiDAR configurado en el S3). La caja viene en escala 0-1000 de la foto.

1. Camara: el centro de la caja da el rumbo = (0,5 - cx) * campo_de_vision.
2. LiDAR: dentro del ancho de la caja se elige el eco que cuadra con su tamano, no el mas cercano.
3. Borde: si el objetivo sale cortado por un lado de la foto, su centro real esta mas alla.
   El rumbo se corrige con el objeto del LiDAR que continua fuera de cuadro (o con el borde).
4. Memoria: si la camara pierde el objeto (muy cerca o fuera de cuadro), se sigue el ultimo
   rumbo mientras el LiDAR confirme que en ese angulo sigue habiendo algo a la distancia esperada.
5. Busqueda: si no se ve nada, el carro no avanza a ciegas. Agrupa los ecos del LiDAR en
   objetos, gira hacia el mas cercano que la camara aun no reviso y, si no queda ninguno,
   barre en un solo sentido. Tras una vuelta completa sin verlo, avanza a otra zona.
6. Entorno: el carro estima su posicion con los giros y avances que ordena y anota en un mapa
   cada objeto que ve (con la distancia del LiDAR). Si busca algo que ya vio, va hacia alli.
7. Esquive: antes de avanzar revisa el pasillo del carro. Si algo lo tapa antes del objetivo,
   lo rodea por el lado libre y despues vuelve a apuntar al objetivo.
"""

import math

ACCIONES = ("explorar", "avanzar", "girar_izquierda", "girar_derecha", "retroceder", "parar")
ECO_PROPIO = 80
TOLERANCIA_GRADOS = 12.0
# El giro mas corto dura 0,15 s (~17 grados). Por debajo de eso el carro se pasa del objetivo.
GIRO_MIN_GRADOS = 17.0
MARGEN_LLEGADA = 130      # mm sobre el radio: para antes de los radio+80 donde frena el firmware
CERCA_SIN_CAMARA = 450    # mm: mas cerca la camara ya tendria que ver el objeto
# Caja alta (de arriba casi hasta abajo de la foto): el objetivo ya esta cerca. La botella
# transparente casi no devuelve eco al LiDAR, asi que lo que tapa el pasillo a menos de
# TAPA_CERCA_MM es ella (o algo pegado a ella) y no se rodea; hasta LLEGADA_CAJA_ALTA se da por llegada.
CAJA_ALTA = 750
TAPA_CERCA_MM = 500
LLEGADA_CAJA_ALTA = 150
HOLGURA_GIRO = 60         # mm: con algo mas cerca, en el frente o un costado, no se pivota
ANCHO_TIPICO_MM = 120     # ancho real supuesto para casar la caja con un eco
GRADOS_POR_SEGUNDO = 110.0
PASOS_MEMORIA = 5
BORDE = 25                # una caja a menos de 25/1000 del lado esta cortada
ALCANCE_OBJETOS = 2500    # mm: mas lejos el LiDAR mide paredes, no objetos
OBJETO_MAX_GRADOS = 70    # un grupo mas ancho es una pared
SALTO_MIN = 200           # mm de diferencia que separan dos objetos vecinos
PASO_BARRIDO = 20.0       # un tercio del campo: la foto siguiente sigue viendo lo de la anterior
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


def _ecos(celdas, rumbo, semiancho):
    semiancho = max(6.0, min(25.0, semiancho))
    return [int(d) for angulo, d in celdas
            if isinstance(d, (int, float)) and d >= ECO_PROPIO and _diferencia(angulo, rumbo) <= semiancho]


def distancia_en(celdas, rumbo, semiancho):
    """Eco mas cercano en [rumbo - semiancho, rumbo + semiancho]. 0 si no hay eco."""
    cercanas = _ecos(celdas, rumbo, semiancho)
    return min(cercanas) if cercanas else 0


def _esperada(ancho_angular):
    if not ancho_angular or ancho_angular < 1:
        return 0
    media = math.radians(min(float(ancho_angular), 80.0) / 2.0)
    if media < 1e-3:
        return 0
    return (ANCHO_TIPICO_MM / 2.0) / math.tan(media)


def _cuadra(distancia, esperada):
    """Un eco a la mitad o al doble de lo que la caja sugiere es otra cosa."""
    if not esperada:
        return True
    return esperada / 2.2 <= distancia <= esperada * 2.2


def distancia_que_cuadra(celdas, rumbo, semiancho, ancho_angular):
    """Eco del sector cuyo alejamiento cuadra con el ancho de la caja. Una caja pequena
    no puede ser la pata de al lado: esa queda mas cerca y se ve grande."""
    candidatas = [d for d in _ecos(celdas, rumbo, semiancho) if _cuadra(d, _esperada(ancho_angular))]
    if not candidatas:
        return 0
    esperada = _esperada(ancho_angular)
    if len(candidatas) == 1 or not esperada:
        return min(candidatas)
    return min(candidatas, key=lambda d: abs(math.log(max(d, 1) / esperada)))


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


def _giro_vista(rumbo):
    """Un solo paso minimo hacia el objeto que ya se ve. El giro completo lo saca de la foto."""
    girado = min(abs(rumbo), GIRO_MIN_GRADOS)
    return ("girar_izquierda" if rumbo > 0 else "girar_derecha"), 0.15, girado


def _cerca_por_camara(caja):
    """Objetos bajos que el LiDAR no alcanza: caja grande y pegada al borde de abajo."""
    return caja[3] >= 920 and (caja[2] - caja[0]) * (caja[3] - caja[1]) >= 90_000


def _caja_llena(caja):
    """La caja va de borde a borde: puede ser la pata que ya tapa la camara, no el objetivo."""
    return caja[2] - caja[0] >= 850 and caja[3] - caja[1] >= 700


def _pegado(celdas, radio):
    """Algo en el frente o un costado, mas cerca que radio+60. Girar ahi barre la esquina."""
    limite = radio + HOLGURA_GIRO
    return any(isinstance(d, (int, float)) and ECO_PROPIO <= d < limite and abs(angulo) <= 100
               for angulo, d in celdas)


def _resultado(accion, motivo, rumbo=None, distancia=0, fuente="", segundos=None, memoria=None):
    salida = {"accion": accion, "motivo": motivo, "rumbo": rumbo, "distancia": int(distancia or 0),
              "fuente": fuente, "memoria": memoria}
    if segundos is not None:
        salida["segundos"] = segundos
    return salida


def _cm(mm):
    return max(1, int(round(float(mm) / 10.0)))


def _lado(rumbo):
    return "izquierda" if rumbo > 0 else "derecha"


def _barrido_fino(destino, memoria):
    """La camara la perdio: un paso minimo a la izquierda, tres a la derecha, cinco a la izquierda
    y asi. Cada orden es el giro mas corto, para que la foto siguiente siga viendo el plano anterior.
    None cuando ese barrido ya cubrio el frente."""
    previa = memoria.get("barrido") if isinstance(memoria, dict) else None
    previa = previa if isinstance(previa, dict) else {}
    lado = previa.get("lado") if previa.get("lado") in (1, -1) else 1
    ancho = previa.get("ancho") if isinstance(previa.get("ancho"), int) and previa["ancho"] >= 1 else 1
    hechos = previa.get("hechos") if isinstance(previa.get("hechos"), int) and previa["hechos"] >= 0 else 0
    total = previa.get("total") if isinstance(previa.get("total"), (int, float)) else 0.0
    if total >= GIRO_MIN_GRADOS * (1 + 3 + 5 + 7):
        return None
    if hechos >= ancho:
        lado = -lado
        ancho += 2
        hechos = 0
    accion, segundos, girado = _giro_vista(lado * GIRO_MIN_GRADOS)
    firmado = girado if lado > 0 else -girado
    return _resultado(accion, "Perdi %s; un paso a la %s, tramo %d (%d de %d)" % (
        destino, _lado(lado), ancho, hechos + 1, ancho),
        firmado, fuente="fino", segundos=segundos,
        memoria={"barrido": {"lado": lado, "ancho": ancho, "hechos": hechos + 1,
                             "total": round(total + girado, 1)}})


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


def _decidir_base(destino, vision, lidar, memoria=None, campo=60.0):
    """Una foto + LiDAR + memoria corta -> accion. decidir() le suma esquive y memoria del entorno."""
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
        distancia = distancia_que_cuadra(celdas, rumbo, ancho_de(caja, campo) / 2 + 4, ancho_de(caja, campo))
        fuente = "camara+lidar" if distancia else "camara"
        nueva = {"rumbo": rumbo, "distancia": distancia, "pasos": 0}
        proxima = distancia_en(celdas, rumbo, ancho_de(caja, campo) / 2 + 4)
        if proxima and proxima < radio:
            return _resultado("retroceder", "Contacto a %d mm, menos que el radio; retrocedo" % proxima,
                              rumbo, proxima, fuente, 0.45, nueva)
        if _caja_llena(caja):
            return _resultado("retroceder", "La caja llena la foto; retrocedo y miro otra vez",
                              rumbo, distancia, fuente, 0.4, nueva)
        frente = distancia_en(celdas, 0.0, 12)
        if corte:
            # Ya esta a unos centimetros y se sale de la foto: es llegada, no otro avance.
            if frente and radio <= frente <= llegada + 80:
                return _resultado("parar", "Llegue: %s se sale de la foto a %d cm" % (destino, _cm(frente)),
                                  rumbo, frente, fuente)
            hacia = rumbo if abs(rumbo) >= 5 else (GIRO_MIN_GRADOS if corte == "izquierda" else -GIRO_MIN_GRADOS)
            accion, segundos, girado = _giro_vista(hacia)
            firmado = girado if hacia > 0 else -girado
            nueva["rumbo"] = round((rumbo or hacia) - firmado, 1)
            detalle = "el LiDAR lo sigue fuera de cuadro" if por == "lidar" else "giro hacia ese borde"
            nombre_fuente = "camara+lidar+borde" if por == "lidar" else fuente + "+borde"
            return _resultado(accion, "%s sale cortado a la %s; un paso para que siga en la foto" % (destino, corte),
                              firmado, distancia, nombre_fuente, segundos, nueva)
        if abs(rumbo) <= GIRO_MIN_GRADOS:
            if distancia and distancia <= llegada:
                return _resultado("parar", "Llegue: %s al frente a %d cm" % (destino, _cm(distancia)),
                                  rumbo, distancia, fuente)
            if _cerca_por_camara(caja):
                # Objeto bajo: el LiDAR puede estar midiendo la pared de atras.
                return _resultado("parar", "Llegue: %s ocupa el frente de la foto" % destino,
                                  rumbo, 0, "camara")
            texto = "%s al frente%s" % (destino, ", a %d cm" % _cm(distancia) if distancia else "")
            orden = _resultado("avanzar", "Objetivo confirmado: " + texto, rumbo, distancia, fuente, memoria=nueva)
            # Descentrada: un avance largo la empuja fuera de la foto. El paso es corto y se vuelve a centrar.
            if abs(rumbo) > 8:
                orden["segundos"] = 0.35
            return orden
        accion, segundos, girado = _giro_vista(rumbo)
        firmado = girado if rumbo > 0 else -girado
        nueva["rumbo"] = round(rumbo - firmado, 1)
        return _resultado(accion, "Objetivo a la %s (%.0f grados); giro un paso" % (_lado(rumbo), abs(rumbo)),
                          firmado, distancia, fuente, segundos, nueva)

    if isinstance(memoria, dict) and isinstance(memoria.get("rumbo"), (int, float)) \
            and isinstance(memoria.get("pasos"), int) and memoria["pasos"] < PASOS_MEMORIA:
        rumbo = float(memoria["rumbo"])
        esperada = memoria.get("distancia") if isinstance(memoria.get("distancia"), int) else 0
        distancia = distancia_en(celdas, rumbo, 12)
        # El eco requiere una distancia previa del objetivo y un cambio compatible con el avance.
        # Si falta esa referencia, un eco en ese rumbo puede ser una persona, una silla o una pared.
        sigue_ahi = bool(distancia and esperada and
                         esperada - ACERCAMIENTO_MAX_MM <= distancia <= esperada * 1.3 + 100)
        distancia_objetivo = distancia if sigue_ahi else esperada
        nueva = {"rumbo": rumbo, "distancia": distancia_objetivo, "pasos": memoria["pasos"] + 1}
        if abs(rumbo) <= GIRO_MIN_GRADOS:
            # Ya la tenia al frente y se salio de la foto al acercarse. El eco sigue ahi: es llegada.
            # Sin distancia previa, sigue_ahi es falso: un eco nuevo no se toma como la botella.
            venia_cerca = esperada <= CERCA_SIN_CAMARA
            if sigue_ahi and venia_cerca and distancia < radio:
                return _resultado("retroceder", "Contacto a %d mm, menos que el radio; retrocedo" % distancia,
                                  rumbo, distancia, "lidar+memoria", 0.45, nueva)
            if sigue_ahi and venia_cerca and distancia <= llegada + 80:
                return _resultado("parar", "Llegue: %s quedo a %d cm y salio de la foto" % (destino, _cm(distancia)),
                                  rumbo, distancia, "lidar+memoria", memoria=nueva)
        fino = _barrido_fino(destino, memoria)
        if fino:
            return fino
    elif isinstance(memoria, dict) and isinstance(memoria.get("barrido"), dict):
        fino = _barrido_fino(destino, memoria)
        if fino:
            return fino
    return _buscar(destino, objetos, memoria, campo)


# ---------------------------------------------------------------- entorno, recuerdo y esquive

MM_POR_SEGUNDO = 300.0     # avance del carro a PWM 140 (aprox.); la camara corrige cada paso
AVANCE_MAX = 1.2           # s: tras este avance se vuelve a mirar
PASILLO_EXTRA = 60         # mm a cada lado del radio del carro
BLOQUEO_MM = 550           # algo en el pasillo mas cerca que esto obliga a rodear
GIRO_RODEO = 50.0          # grados que gira para salir del pasillo tapado
GIRO_EXTRA = 30.0
PASO_RODEO = 0.8           # s de avance al costado del obstaculo
INTENTOS_RODEO = 3
MAPA_MAX = 40
MISMO_OBJETO_MM = 500
ALCANCE_MAPA = 4000
USOS_RECUERDO = 4
BUSCANDO = ("barrido", "lidar", "exploracion")


MIN_CONFIANZA_MAPA = 0.5
ACERCAMIENTO_MAX_MM = 550   # un avance (1.2 s a ~300 mm/s) mas holgura del LiDAR


def _normal_nombre(texto):
    return str(texto or "").strip().lower().translate(str.maketrans("áéíóúüñ", "aeiouun"))


def _entorno(memoria):
    previo = memoria.get("entorno") if isinstance(memoria, dict) else None
    previo = previo if isinstance(previo, dict) else {}
    pose = previo.get("pose") if isinstance(previo.get("pose"), dict) else {}
    pose = {k: float(pose.get(k, 0.0)) if isinstance(pose.get(k), (int, float)) else 0.0 for k in ("x", "y", "th")}
    mapa = [dict(o) for o in previo.get("mapa", []) if isinstance(o, dict) and isinstance(o.get("x"), (int, float))
            and isinstance(o.get("y"), (int, float)) and isinstance(o.get("etiqueta"), str)][-MAPA_MAX:]
    paso = previo.get("paso") if isinstance(previo.get("paso"), int) else 0
    return {"pose": pose, "mapa": mapa, "paso": paso + 1}


def _a_mundo(pose, rumbo, distancia):
    angulo = math.radians(pose["th"] + rumbo)
    return pose["x"] + distancia * math.cos(angulo), pose["y"] + distancia * math.sin(angulo)


def _desde_carro(pose, x, y):
    """(rumbo relativo en grados, distancia en mm) de un punto del mapa visto desde el carro."""
    dx, dy = x - pose["x"], y - pose["y"]
    return _normal(math.degrees(math.atan2(dy, dx)) - pose["th"]), int(math.hypot(dx, dy))


def anotar_mapa(entorno, destino, vision, celdas, campo):
    """Cada objeto con caja y distancia del LiDAR queda en el mapa (el objetivo con su nombre)."""
    objetos = vision.get("objetos") if isinstance(vision, dict) else None
    objetos = list(objetos) if isinstance(objetos, list) else []
    caja = vision.get("caja") if isinstance(vision, dict) else None
    if vision.get("visible") and isinstance(caja, list) and not any(
            isinstance(o, dict) and o.get("objetivo") for o in objetos):
        objetos.append({"etiqueta": destino, "caja": caja, "objetivo": True})
    for objeto in objetos:
        caja = objeto.get("caja") if isinstance(objeto, dict) else None
        if not isinstance(caja, list) or len(caja) != 4:
            continue
        rumbo = rumbo_de(caja, campo)
        distancia = distancia_que_cuadra(celdas, rumbo, ancho_de(caja, campo) / 2 + 4, ancho_de(caja, campo))
        if not distancia or distancia > ALCANCE_MAPA:
            continue
        etiqueta = _normal_nombre(destino if objeto.get("objetivo") else objeto.get("etiqueta"))
        if not etiqueta:
            continue
        confianza = objeto.get("confianza")
        if isinstance(confianza, (int, float)) and confianza < MIN_CONFIANZA_MAPA:
            continue   # una caja dudosa no se recuerda: luego llevaria al carro a un objeto que no existe
        if not objeto.get("objetivo") and etiqueta == _normal_nombre(destino):
            continue   # la vision la descarto como el objetivo: no puede volver como recuerdo del objetivo
        x, y = _a_mundo(entorno["pose"], rumbo, distancia)
        igual = next((o for o in entorno["mapa"] if o["etiqueta"] == etiqueta
                      and math.hypot(o["x"] - x, o["y"] - y) <= MISMO_OBJETO_MM), None)
        if igual:
            igual.update(x=round((igual["x"] + x) / 2), y=round((igual["y"] + y) / 2), paso=entorno["paso"], usos=0)
        else:
            entorno["mapa"].append({"etiqueta": etiqueta, "x": round(x), "y": round(y), "paso": entorno["paso"], "usos": 0})
    entorno["mapa"] = entorno["mapa"][-MAPA_MAX:]


def obstaculo_en_pasillo(celdas, radio, hasta):
    """(distancia hacia adelante, lado) del eco mas cercano dentro del pasillo del carro.
    lado: 1 si el obstaculo cae mas a la izquierda, -1 a la derecha. (0, 0) si esta libre."""
    medio = radio + PASILLO_EXTRA
    cercano, lateral = 0, 0.0
    for angulo, d in celdas:
        if d < ECO_PROPIO:
            continue
        x = d * math.cos(math.radians(angulo))
        y = d * math.sin(math.radians(angulo))
        if 0 < x <= hasta and abs(y) <= medio and (not cercano or x < cercano):
            cercano, lateral = int(x), y
    return cercano, (1 if lateral > 0 else -1) if cercano else 0


def espacio_lado(celdas, lado):
    """Eco mas cercano entre 20 y 100 grados hacia ese lado (sin eco = abierto)."""
    cerca = [d for angulo, d in celdas if d >= ECO_PROPIO and 20 <= angulo * lado <= 100]
    return min(cerca) if cerca else 8000


def _lado_rodeo(celdas, lado_obstaculo, rumbo, radio):
    izquierda, derecha = espacio_lado(celdas, 1), espacio_lado(celdas, -1)
    estrecho = radio + 250
    if izquierda < estrecho <= derecha:
        return -1
    if derecha < estrecho <= izquierda:
        return 1
    if lado_obstaculo:
        return -lado_obstaculo
    return 1 if (rumbo or 0) >= 0 else -1


def _con_segundos(decision, celdas, radio):
    """Un avance hacia el objetivo dura lo justo para acercarse (luego se vuelve a mirar)."""
    if decision["accion"] == "avanzar" and "segundos" not in decision:
        distancia = decision.get("distancia") or 0
        falta = distancia - (radio + MARGEN_LLEGADA) if distancia else MM_POR_SEGUNDO * 0.8
        decision["segundos"] = round(max(0.3, min(AVANCE_MAX, falta / MM_POR_SEGUNDO)), 2)
    return decision


def _mover_pose(entorno, decision, celdas, radio):
    """La pose prevista tras ejecutar la decision (giros por tiempo, avances hasta el obstaculo)."""
    pose, accion = entorno["pose"], decision["accion"]
    segundos = decision.get("segundos") if isinstance(decision.get("segundos"), (int, float)) else 0.0
    if accion in ("girar_izquierda", "girar_derecha"):
        girado = segundos * GRADOS_POR_SEGUNDO
        rumbo = decision.get("rumbo")
        if isinstance(rumbo, (int, float)) and rumbo:
            girado = min(girado, abs(rumbo))
        pose["th"] = _normal(pose["th"] + (girado if accion == "girar_izquierda" else -girado))
    elif accion == "retroceder":
        recorrido = MM_POR_SEGUNDO * 0.7 * (segundos or 0.4)
        pose["x"] -= recorrido * math.cos(math.radians(pose["th"]))
        pose["y"] -= recorrido * math.sin(math.radians(pose["th"]))
    elif accion in ("avanzar", "explorar"):
        frente = distancia_en(celdas, 0.0, 10)
        tope = max(0, frente - radio - 80) if frente else 10_000
        recorrido = min(MM_POR_SEGUNDO * (segundos or 0.8) * (1.0 if accion == "avanzar" else 0.5), tope)
        pose["x"] += recorrido * math.cos(math.radians(pose["th"]))
        pose["y"] += recorrido * math.sin(math.radians(pose["th"]))
    pose.update(x=round(pose["x"]), y=round(pose["y"]), th=round(pose["th"], 1))


def _recordar(destino, entorno, celdas, radio):
    """Si busca algo que ya vio, va hacia donde lo anoto. Si llega y no esta, lo olvida."""
    nombre = _normal_nombre(destino)
    recuerdos = [o for o in entorno["mapa"] if o["etiqueta"] == nombre]
    if not recuerdos:
        return None
    recuerdo = max(recuerdos, key=lambda o: o.get("paso", 0))
    rumbo, distancia = _desde_carro(entorno["pose"], recuerdo["x"], recuerdo["y"])
    recuerdo["usos"] = recuerdo.get("usos", 0) + 1
    alineado = abs(rumbo) <= TOLERANCIA_GRADOS
    if recuerdo["usos"] > USOS_RECUERDO or (alineado and distancia <= 450):
        # Ya esta al frente y cerca, y no lo ve: ya no esta ahi (o el mapa se corrio).
        entorno["mapa"].remove(recuerdo)
        return None
    if not alineado:
        accion, segundos, _girado = _giro(rumbo)
        return _resultado(accion, "Recuerdo %s a la %s (%.0f grados, %d cm); giro hacia alli" % (
            destino, _lado(rumbo), abs(rumbo), distancia / 10), rumbo, distancia, "mapa", segundos)
    return _resultado("avanzar", "Recuerdo %s al frente a %d cm; me acerco" % (destino, distancia / 10),
                      rumbo, distancia, "mapa")


def _girada(memoria, grados):
    """La memoria corta guarda el rumbo del objetivo relativo al carro: si el carro gira, cambia."""
    if not isinstance(memoria, dict) or not isinstance(memoria.get("rumbo"), (int, float)):
        return memoria
    return dict(memoria, rumbo=_normal(memoria["rumbo"] - grados))


def _tapa_es_objetivo(celdas, radio, vision, decision, campo):
    """(distancia hacia adelante de lo que tapa el pasillo, solo_camara). La distancia es 0 si lo que
    tapa no es el objetivo. solo_camara: ningun eco cae en la caja, pero la caja alta dice que esta cerca. Una botella es mas angosta que el ancho
    tipico y el eco que cuadra con la caja puede ser uno de atras."""
    caja = vision.get("caja") if isinstance(vision, dict) else None
    rumbo = decision.get("rumbo")
    if not isinstance(caja, list) or len(caja) != 4 or not isinstance(rumbo, (int, float)):
        return 0, False
    cerca, _lado = obstaculo_en_pasillo(celdas, radio, BLOQUEO_MM)
    if not cerca:
        return 0, False
    semiancho = ancho_de(caja, campo) / 2 + 4
    for angulo, d in celdas:
        if d < ECO_PROPIO or _diferencia(angulo, rumbo) > semiancho:
            continue
        if abs(d * math.cos(math.radians(angulo)) - cerca) <= 100:
            # La pata de delante no es la botella: la caja, por su tamano, dice que esta mas lejos.
            if not _cuadra(cerca, _esperada(ancho_de(caja, campo))):
                return 0, False
            return cerca, False
    if caja[3] - caja[1] >= CAJA_ALTA and cerca <= TAPA_CERCA_MM:
        return cerca, True
    return 0, False


def _rodeo(destino, decision, rodeo, celdas, radio, corta=None):
    """Rodea lo que tapa el pasillo. rodeo: estado del rodeo en curso o None.
    corta: la memoria corta previa (la de la decision base supone que se hizo otra cosa)."""
    if rodeo is None:
        hasta = (decision.get("distancia") or 0) - 200 if decision.get("distancia") else BLOQUEO_MM
        hasta = min(BLOQUEO_MM, hasta)
        cerca, lado_obstaculo = obstaculo_en_pasillo(celdas, radio, hasta) if hasta > 0 else (0, 0)
        if not cerca:
            return decision, None
        lado = _lado_rodeo(celdas, lado_obstaculo, decision.get("rumbo"), radio)
        nuevo = {"lado": lado, "fase": "girado", "intentos": 1}
        segundos = round(GIRO_RODEO / GRADOS_POR_SEGUNDO, 2)
        return _resultado("girar_izquierda" if lado > 0 else "girar_derecha",
                          "Algo tapa el camino a %d cm antes de %s; lo rodeo por la %s" % (
                              cerca / 10, destino, _lado(lado)),
                          GIRO_RODEO * lado, cerca, "esquive", segundos,
                          _girada(decision.get("memoria"), GIRO_RODEO * lado)), nuevo
    lado = rodeo["lado"]
    cerca, _ = obstaculo_en_pasillo(celdas, radio, BLOQUEO_MM)
    previa = corta
    if isinstance(corta, dict) and "rumbo" in corta:
        previa = dict(corta, pasos=(corta.get("pasos") or 0) + 1)
    if rodeo["fase"] == "girado" and not cerca:
        return _resultado("avanzar", "Paso al costado del obstaculo", 0, 0, "esquive", PASO_RODEO,
                          previa), {"lado": lado, "fase": "paso", "intentos": rodeo["intentos"]}
    if rodeo["fase"] == "girado" and rodeo["intentos"] < INTENTOS_RODEO:
        segundos = round(GIRO_EXTRA / GRADOS_POR_SEGUNDO, 2)
        return _resultado("girar_izquierda" if lado > 0 else "girar_derecha",
                          "Sigue tapado; giro un poco mas a la %s" % _lado(lado), GIRO_EXTRA * lado, cerca,
                          "esquive", segundos, _girada(previa, GIRO_EXTRA * lado)), \
            dict(rodeo, intentos=rodeo["intentos"] + 1)
    # Ya paso al costado (o no hubo salida): vuelve a la decision normal, que reapunta al objetivo.
    return decision, None


def decidir(destino, vision, lidar, memoria=None, campo=60.0):
    """Decision completa: la base (camara + LiDAR + memoria corta), mas el mapa del entorno,
    el recuerdo de lo ya visto y el esquive de lo que tapa el camino."""
    previa = memoria if isinstance(memoria, dict) else {}
    entorno = _entorno(previa)
    corta = {k: v for k, v in previa.items() if k not in ("entorno", "rodeo")} or None
    decision = _decidir_base(destino, vision, lidar, corta, campo)
    celdas = _celdas(lidar)
    radio = lidar.get("radio") if isinstance(lidar.get("radio"), int) else 150
    if lidar.get("falla"):
        return decision
    anotar_mapa(entorno, destino, vision, celdas, campo)

    if decision["fuente"] in BUSCANDO:
        recuerdo = _recordar(destino, entorno, celdas, radio)
        if recuerdo:
            recuerdo["memoria"] = decision.get("memoria")
            decision = recuerdo
    rodeo = previa.get("rodeo") if isinstance(previa.get("rodeo"), dict) else None
    tapa, solo_camara = 0, False
    if decision["accion"] == "avanzar" and str(decision.get("fuente", "")).startswith("camara"):
        tapa, solo_camara = _tapa_es_objetivo(celdas, radio, vision, decision, campo)
    if tapa:
        rodeo = None
        if tapa < radio:
            decision = _resultado("retroceder", "Contacto a %d mm, menos que el radio; retrocedo" % tapa,
                                  decision.get("rumbo"), tapa, decision.get("fuente"), 0.45, decision.get("memoria"))
        elif tapa <= radio + MARGEN_LLEGADA + (LLEGADA_CAJA_ALTA if solo_camara else 0):
            decision = _resultado("parar", "Llegue: %s al frente a %d cm" % (destino, _cm(tapa)),
                                  decision.get("rumbo"), tapa, decision.get("fuente"), memoria=decision.get("memoria"))
        else:
            decision = dict(decision, distancia=tapa,
                            motivo="Objetivo confirmado: %s al frente, a %d cm" % (destino, _cm(tapa)))
            decision.pop("segundos", None)
    elif str(decision.get("fuente", "")).startswith("camara") or decision["accion"] == "parar":
        # La camara ve el objetivo. Si hay un eco que cuadra con la caja, es el y no se rodea.
        # Si el pasillo esta tapado por un eco que no cuadra, es otra cosa: se rodea.
        if (decision["accion"] == "avanzar" and not decision.get("distancia")
                and obstaculo_en_pasillo(celdas, radio, BLOQUEO_MM)[0]):
            decision, rodeo = _rodeo(destino, decision, rodeo, celdas, radio, corta)
        else:
            rodeo = None
    elif rodeo or decision["accion"] == "avanzar":
        decision, rodeo = _rodeo(destino, decision, rodeo, celdas, radio, corta)
    if str(decision.get("accion", "")).startswith("girar") and _pegado(celdas, radio):
        decision = _resultado("retroceder", "Hay algo a menos de %d mm; retrocedo antes de girar" % (radio + HOLGURA_GIRO),
                              fuente="esquive", segundos=0.4, memoria=decision.get("memoria"))
        rodeo = None
    decision = _con_segundos(decision, celdas, radio)
    _mover_pose(entorno, decision, celdas, radio)
    nueva = dict(decision.get("memoria") or {})
    nueva["entorno"] = entorno
    if rodeo:
        nueva["rodeo"] = rodeo
    decision["memoria"] = nueva
    return decision
