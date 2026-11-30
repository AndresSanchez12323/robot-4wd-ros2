"""Revisa todos los servicios a la vez: el tiempo total es el del mas lento, no la suma."""

from concurrent.futures import ThreadPoolExecutor


def evaluar(servicios):
    faltan = [item["nombre"] for item in servicios if not item.get("sano")]
    return {"listo": not faltan, "faltan": faltan, "servicios": servicios}


def revisar(destinos, consultar):
    """destinos: [(nombre, url)]. consultar(url) -> (codigo, datos)."""
    def uno(par):
        nombre, url = par
        if not url:
            return {"nombre": nombre, "sano": False, "detalle": "sin direccion"}
        codigo, datos = consultar(url.rstrip("/") + "/salud")
        sano = codigo == 200 and isinstance(datos, dict) and datos.get("sano") is True
        detalle = str(datos.get("detalle") or "listo")[:120] if sano else "apagado"
        return {"nombre": nombre, "sano": sano, "detalle": detalle}

    if not destinos:
        return evaluar([])
    with ThreadPoolExecutor(max_workers=len(destinos)) as hilos:
        return evaluar(list(hilos.map(uno, destinos)))
