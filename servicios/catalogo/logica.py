"""Lugares y objetos que el robot sabe buscar, y como reconocer sus nombres."""

import json
import re
import threading
from pathlib import Path

ARCHIVO = Path(__file__).resolve().parent / "catalogo.json"
MAX_LUGARES = 80
_SIN_TILDE = str.maketrans("áéíóúüñ", "aeiouun")
_candado = threading.Lock()


def valido(catalogo):
    if not isinstance(catalogo, list) or not 1 <= len(catalogo) <= MAX_LUGARES:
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


def cargar(ruta=ARCHIVO):
    catalogo = json.loads(Path(ruta).read_text(encoding="utf-8"))
    if not valido(catalogo):
        raise ValueError("catalogo invalido")
    return catalogo


def _buscar(destino, catalogo):
    if not isinstance(destino, str) or not isinstance(catalogo, list):
        return None
    pedido = destino.strip().lower()
    for lugar in catalogo:
        if not isinstance(lugar, dict):
            continue
        nombre = lugar.get("nombre")
        if isinstance(nombre, str) and nombre.strip().lower() == pedido:
            return lugar
    return None


def _coincide(visto, alias):
    alias = alias.strip().lower()
    if not alias or visto == alias:
        return bool(alias)
    return len(alias) >= 4 and alias in visto


def pistas_de(destino, catalogo):
    lugar = _buscar(destino, catalogo)
    pistas = lugar.get("pistas") if lugar else None
    if not isinstance(pistas, list):
        return []
    return [pista.strip() for pista in pistas if isinstance(pista, str) and pista.strip()][:8]


def _palabra(texto):
    """Nombre corto para guardar: letras y espacios, sin tildes. Vacio si no sirve."""
    if not isinstance(texto, str):
        return ""
    limpio = " ".join(texto.strip().lower().translate(_SIN_TILDE).split())
    if len(limpio) < 2 or not re.fullmatch(r"[a-z][a-z ]{0,29}", limpio):
        return ""
    return limpio


def guardar(ruta, catalogo):
    if not valido(catalogo):
        raise ValueError("catalogo invalido")
    destino = Path(ruta)
    destino.parent.mkdir(parents=True, exist_ok=True)
    temporal = destino.with_suffix(destino.suffix + ".tmp")
    temporal.write_text(json.dumps(catalogo, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporal.replace(destino)


def abrir(semilla=ARCHIVO, datos=None):
    """El archivo vivo guarda las palabras nuevas. Si no existe, copia la lista de fabrica."""
    ruta = Path(datos) if datos else semilla.parent / "datos" / "catalogo.json"
    if ruta.exists():
        try:
            return cargar(ruta), ruta
        except (OSError, ValueError, json.JSONDecodeError):
            pass
    catalogo = cargar(semilla)
    try:
        guardar(ruta, catalogo)
    except OSError:
        pass
    return catalogo, ruta


def anotar_palabra(nombre, catalogo, ruta):
    """Agrega un nombre que no estaba. False si ya estaba, si no es un nombre o si la lista esta llena."""
    palabra = _palabra(nombre)
    if not palabra:
        return False
    with _candado:
        if any(isinstance(lugar, dict) and _palabra(lugar.get("nombre")) == palabra for lugar in catalogo):
            return False
        if len(catalogo) >= MAX_LUGARES:
            return False
        ident = max(lugar["id"] for lugar in catalogo) + 1
        if ident > 99:
            return False
        catalogo.append({"id": ident, "nombre": palabra, "pistas": []})
        try:
            guardar(ruta, catalogo)
        except OSError:
            catalogo.pop()
            return False
    return True


def nombre_visto(destino, objeto, catalogo):
    """Acepta el nombre del catalogo, una pista o una frase que lo contenga."""
    if not isinstance(objeto, str):
        return objeto
    lugar = _buscar(destino, catalogo)
    if not lugar:
        return objeto
    visto = objeto.strip().lower()
    alias = [lugar["nombre"]] + [pista for pista in lugar.get("pistas", []) if isinstance(pista, str)]
    if any(_coincide(visto, item) for item in alias):
        return lugar["nombre"]
    return objeto
