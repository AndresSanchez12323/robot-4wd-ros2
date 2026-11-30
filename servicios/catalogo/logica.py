"""Lugares y objetos que el robot sabe buscar, y como reconocer sus nombres."""

import json
from pathlib import Path

ARCHIVO = Path(__file__).resolve().parent / "catalogo.json"


def valido(catalogo):
    if not isinstance(catalogo, list) or not 1 <= len(catalogo) <= 30:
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
