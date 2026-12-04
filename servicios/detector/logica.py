"""Detector rapido (YOLO-World): vocabulario, cajas en escala 0-1000 y eleccion del objetivo.

Devuelve lo mismo que el VLM (/ver), asi el orquestador y el VLA no distinguen quien miro:
  {"visible", "objeto", "caja", "lado", "objetos": [{"etiqueta", "caja", "objetivo", "confianza"}]}
YOLO-World entiende texto en ingles: cada nombre en espanol lleva su descripcion en ingles.
"""

import re

# Objetos del catalogo y otros comunes en una casa o un salon. (espanol, ingles)
VOCABULARIO = (
    ("gaseosa", "soda can"), ("celular", "cell phone"), ("bolsa", "bag"), ("gafas", "glasses"),
    ("botella", "bottle"), ("libro", "book"), ("llaves", "keys"), ("zapato", "shoe"),
    ("silla", "chair"), ("mesa", "table"), ("pelota", "ball"), ("mochila", "backpack"),
    ("cuaderno", "notebook"), ("lapiz", "pencil"), ("esfero", "pen"), ("borrador", "eraser"),
    ("marcador", "marker"), ("cartuchera", "pencil case"),
    ("persona", "person"), ("portatil", "laptop"), ("monitor", "computer monitor"),
    ("teclado", "keyboard"), ("mouse", "computer mouse"), ("taza", "cup"), ("puerta", "door"),
    ("caja", "box"), ("planta", "potted plant"), ("sofa", "sofa"), ("cama", "bed"),
    ("televisor", "television"), ("basurera", "trash can"), ("inodoro", "toilet"),
)
MAX_OBJETOS = 15
MIN_CONFIANZA = 0.45        # por debajo no se dibuja: evita marcas en sombras y reflejos
MIN_OBJETIVO = 0.50         # para tomarlo como el objetivo pedido
_SIN_TILDE = str.maketrans("áéíóúüñ", "aeiouun")


def normal(texto):
    return texto.strip().lower().translate(_SIN_TILDE) if isinstance(texto, str) else ""


_POR_NOMBRE = {normal(es): en for es, en in VOCABULARIO}
_POR_INGLES = {en: es for es, en in VOCABULARIO}


def clases_para(objetivo, pistas=None):
    """Lista de clases (ingles) y las clases que cuentan como el objetivo (vacia sin objetivo).

    Si el objetivo no esta en el vocabulario, se agregan su nombre y sus pistas como clases:
    YOLO-World acepta cualquier texto, y cualquiera de ellas cuenta como el objetivo."""
    clases = [en for _es, en in VOCABULARIO]
    nombre = normal(objetivo)
    if not nombre:
        return clases, frozenset()
    if nombre in _POR_NOMBRE:
        return clases, frozenset([_POR_NOMBRE[nombre]])
    candidatas = [normal(p) for p in (pistas if isinstance(pistas, list) else [])]
    for limpia in candidatas:
        if limpia in _POR_NOMBRE:
            return clases, frozenset([_POR_NOMBRE[limpia]])
        if limpia in _POR_INGLES:
            return clases, frozenset([limpia])
    extras = []
    for texto in [nombre] + candidatas:
        if texto and re.fullmatch(r"[a-z ]{3,30}", texto) and texto not in extras and texto not in clases:
            extras.append(texto)
    extras = extras[:5]
    return clases + extras, frozenset(extras)


def etiqueta_de(clase, objetivo=None, clases_objetivo=frozenset()):
    """Nombre en espanol para el panel. Las clases del objetivo llevan su nombre."""
    if clase in clases_objetivo and objetivo:
        return normal(objetivo)
    return _POR_INGLES.get(clase, clase)


def _caja(xyxy, ancho, alto):
    x1, y1, x2, y2 = (float(v) for v in xyxy)
    escala = lambda v, total: max(0, min(1000, int(round(v / total * 1000))))
    caja = [escala(x1, ancho), escala(y1, alto), escala(x2, ancho), escala(y2, alto)]
    if caja[2] - caja[0] < 5 or caja[3] - caja[1] < 5:
        return None
    return caja


def lado_de(caja):
    if not caja:
        return "indeterminada"
    centro = (caja[0] + caja[2]) / 2
    if centro < 380:
        return "izquierda"
    if centro > 620:
        return "derecha"
    return "frente"


def _area(caja):
    return (caja[2] - caja[0]) * (caja[3] - caja[1])


def armar(detecciones, ancho, alto, objetivo=None, clases_objetivo=frozenset()):
    """detecciones: [(xyxy, clase_ingles, confianza)] en pixeles. Devuelve el formato del VLM."""
    objetos = []
    candidatos = []
    for xyxy, clase, confianza in detecciones:
        caja = _caja(xyxy, ancho, alto)
        if not caja:
            continue
        es_objetivo = clase in clases_objetivo
        if confianza < (MIN_OBJETIVO if es_objetivo else MIN_CONFIANZA):
            continue
        objeto = {"etiqueta": etiqueta_de(clase, objetivo, clases_objetivo), "caja": caja,
                  "objetivo": False, "confianza": round(float(confianza), 2)}
        objetos.append(objeto)
        if es_objetivo:
            candidatos.append(objeto)
    objetos.sort(key=lambda o: -o["confianza"])
    objetos = objetos[:MAX_OBJETOS]
    # El objetivo: el mas seguro; entre parecidos, el mas grande (el mas cercano).
    elegido = max((o for o in candidatos if o in objetos),
                  key=lambda o: (o["confianza"] >= 0.4, _area(o["caja"]) * o["confianza"]), default=None)
    if elegido:
        elegido["objetivo"] = True
        return {"visible": True, "objeto": elegido["etiqueta"], "caja": elegido["caja"],
                "lado": lado_de(elegido["caja"]), "objetos": objetos}
    principal = max(objetos, key=lambda o: _area(o["caja"]))["etiqueta"] if objetos else "nada"
    return {"visible": False, "objeto": principal, "caja": None, "lado": "indeterminada", "objetos": objetos}
