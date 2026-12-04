"""Convierte una frase en la lista ordenada de lugares del catalogo."""

import json
import re
from urllib.request import Request, urlopen

LIMITE_TEXTO = 500
LIMITE_LUGARES = 8


def catalogo_valido(catalogo):
    if not isinstance(catalogo, list) or not 1 <= len(catalogo) <= 80:
        return False
    vistos = set()
    for lugar in catalogo:
        if not isinstance(lugar, dict):
            return False
        ident, nombre, pistas = lugar.get("id"), lugar.get("nombre"), lugar.get("pistas", [])
        if not isinstance(ident, int) or not 1 <= ident <= 99 or ident in vistos:
            return False
        if not isinstance(nombre, str) or not 1 <= len(nombre) <= 40:
            return False
        if not isinstance(pistas, list) or len(pistas) > 12:
            return False
        if any(not isinstance(pista, str) or not pista or len(pista) > 80 for pista in pistas):
            return False
        vistos.add(ident)
    return True


def extraer_json(texto):
    limpio = texto.strip()
    if limpio.startswith("```"):
        limpio = re.sub(r"^```(?:json)?", "", limpio).strip()
        limpio = re.sub(r"```$", "", limpio).strip()
    inicio, fin = limpio.find("{"), limpio.rfind("}")
    if inicio < 0 or fin < inicio:
        raise ValueError("sin objeto")
    datos = json.loads(limpio[inicio:fin + 1])
    if not isinstance(datos, dict):
        raise ValueError("objeto")
    return datos


def _libre(texto):
    limpio = " ".join(texto.strip().lower().split())
    if not 2 <= len(limpio) <= 30 or not all(c.isalpha() or c in " -" for c in limpio):
        raise ValueError("objeto libre")
    return limpio


def normalizar(respuesta, catalogo):
    """Ids del catalogo (o su nombre) y objetos libres que la camara puede buscar. Libre = id 0."""
    datos = extraer_json(respuesta)
    objetivos = datos.get("objetivos", datos.get("lugares"))
    if not isinstance(objetivos, list) or not objetivos or len(objetivos) > LIMITE_LUGARES:
        raise ValueError("lugares")
    permitidos = {lugar["id"]: lugar["nombre"] for lugar in catalogo}
    por_nombre = {nombre.lower(): ident for ident, nombre in permitidos.items()}
    lugares, nombres = [], []
    for item in objetivos:
        if isinstance(item, str) and item.strip().isdigit():
            item = int(item)
        if isinstance(item, int):
            if item not in permitidos:
                raise ValueError("lugar")
            lugares.append(item)
            nombres.append(permitidos[item])
            continue
        if not isinstance(item, str):
            raise ValueError("lugar")
        nombre = _libre(item)
        ident = por_nombre.get(nombre, 0)
        lugares.append(ident)
        nombres.append(permitidos.get(ident, nombre))
    return {"lugares": lugares, "nombres": nombres}


def mensaje(texto, catalogo):
    return {
        "temperature": 0,
        "max_tokens": 160,
        "messages": [
            {"role": "system", "content": (
                "Eres el cerebro de lenguaje de un robot movil con camara y LiDAR. "
                "De la frase saca, en orden, los objetos o lugares a los que el robot debe ir. "
                "Si esta en el catalogo usa su id (numero). Interpreta necesidades: "
                "'tengo sed' es una bebida del catalogo; 'lavarme los dientes' es el bano. "
                "El objetivo es la cosa a la que hay que ir, no donde esta apoyada: "
                "en 'el control remoto que esta en el sofa' el objetivo es \"control remoto\", "
                "no el sofa ni la silla. Usa un id solo si ese lugar u objeto es justo el pedido. "
                "Si pide un objeto fisico que no esta en el catalogo, igual aceptalo y escribe "
                "su nombre corto en espanol y en singular como texto. 've a la persona' es "
                "\"persona\" aunque persona no este en la lista. Por ejemplo \"taza\". "
                "Acepta cualquier idioma. Responde solo JSON {\"objetivos\":[5,\"taza\"]}. "
                "Si la frase no pide ir a nada, responde {\"objetivos\":[]}."
            )},
            {"role": "user", "content": json.dumps(
                {"frase": texto, "catalogo": catalogo}, ensure_ascii=False)},
        ],
    }


def pedir_modelo(url, cuerpo, timeout=60):
    solicitud = Request(
        url.rstrip("/") + "/v1/chat/completions",
        data=json.dumps(cuerpo).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(solicitud, timeout=timeout) as respuesta:
        datos = json.loads(respuesta.read(1_000_000).decode())
    return datos["choices"][0]["message"]["content"]


def modelo_sano(url, timeout=2):
    try:
        with urlopen(url.rstrip("/") + "/health", timeout=timeout) as respuesta:
            return 200 <= respuesta.status < 300
    except (OSError, ValueError):
        return False
