"""Detecta los objetos de la foto con cajas (bbox_2d de Qwen3-VL, escala 0-1000) y marca el pedido."""

import base64
import json
from urllib.request import Request, urlopen

LADOS = ("frente", "izquierda", "derecha", "indeterminada")
MAX_OBJETOS = 12
MAX_EN_VIVO = 8
# Fondo y etiquetas vacias: no sirven para buscar ni para el panel.
FONDO = {"pared", "paredes", "suelo", "piso", "techo", "objeto", "objetos", "cosa"}
# Una caja que el propio modelo califica por debajo de esto no cuenta como el objetivo:
# en fotos oscuras marca patas y respaldos como la botella con 0.1-0.15.
MIN_OBJETIVO = 0.5


def jpeg_valido(codificado):
    if not isinstance(codificado, str) or not 100 <= len(codificado) <= 1_800_000:
        return False
    try:
        datos = base64.b64decode(codificado, validate=True)
    except (ValueError, TypeError):
        return False
    return datos.startswith(b"\xff\xd8") and datos.endswith(b"\xff\xd9") and len(datos) <= 1_200_000


def _si(valor):
    if isinstance(valor, bool):
        return valor
    if valor in (0, 1):
        return bool(valor)
    return isinstance(valor, str) and valor.strip().lower() in ("true", "si", "sí", "yes", "1", "verdadero")


def _caja(valor):
    if not isinstance(valor, (list, tuple)) or len(valor) != 4:
        return None
    try:
        x1, y1, x2, y2 = (int(round(float(v))) for v in valor)
    except (TypeError, ValueError):
        return None
    x1, x2 = sorted((max(0, min(1000, x1)), max(0, min(1000, x2))))
    y1, y2 = sorted((max(0, min(1000, y1)), max(0, min(1000, y2))))
    if x2 - x1 < 5 or y2 - y1 < 5:
        return None
    return [x1, y1, x2, y2]


def lado_de(caja):
    if not caja:
        return "indeterminada"
    centro = (caja[0] + caja[2]) / 2
    if centro < 380:
        return "izquierda"
    if centro > 620:
        return "derecha"
    return "frente"


def _confianza(valor):
    try:
        numero = float(valor)
    except (TypeError, ValueError):
        return None
    if numero != numero or not 0.0 <= numero <= 1.0:
        return None
    return round(numero, 2)


def _area(caja):
    return (caja[2] - caja[0]) * (caja[3] - caja[1])


def _json_de(texto):
    limpio = texto.strip()
    if limpio.startswith("```"):
        limpio = limpio.strip("`")
        limpio = limpio[4:] if limpio.lower().startswith("json") else limpio
    inicio = min([i for i in (limpio.find("{"), limpio.find("[")) if i >= 0], default=-1)
    if inicio < 0:
        raise ValueError("sin json")
    fin = max(limpio.rfind("}"), limpio.rfind("]"))
    return json.loads(limpio[inicio:fin + 1])


def extraer(texto):
    """Acepta {"objetos":[{etiqueta,bbox_2d,es_objetivo}]} o directamente la lista."""
    datos = _json_de(texto)
    lista = datos.get("objetos") if isinstance(datos, dict) else datos
    if not isinstance(lista, list):
        raise ValueError("objetos")
    objetos = []
    for item in lista[:MAX_OBJETOS * 2]:
        if not isinstance(item, dict):
            continue
        caja = _caja(item.get("bbox_2d", item.get("caja")))
        etiqueta = item.get("etiqueta", item.get("label"))
        if not caja or not isinstance(etiqueta, str) or not etiqueta.strip():
            continue
        if etiqueta.strip().lower() in FONDO:
            continue
        objeto = {"etiqueta": etiqueta.strip()[:40], "caja": caja, "objetivo": _si(item.get("es_objetivo"))}
        confianza = _confianza(item.get("confianza"))
        if confianza is not None:
            objeto["confianza"] = confianza
        objetos.append(objeto)
        if len(objetos) >= MAX_OBJETOS:
            break
    pedidos = [obj for obj in objetos
               if obj["objetivo"] and obj.get("confianza", MIN_OBJETIVO) >= MIN_OBJETIVO]
    elegido = max(pedidos, key=lambda obj: _area(obj["caja"])) if pedidos else None
    for obj in objetos:
        obj["objetivo"] = obj is elegido
    if elegido:
        return {"visible": True, "objeto": elegido["etiqueta"], "caja": elegido["caja"],
                "lado": lado_de(elegido["caja"]), "objetos": objetos}
    principal = max(objetos, key=lambda obj: _area(obj["caja"]))["etiqueta"] if objetos else "nada"
    return {"visible": False, "objeto": principal, "caja": None, "lado": "indeterminada", "objetos": objetos}


def mensaje(objeto, imagen, pistas=None):
    """Sin objeto (camara en vivo) solo detecta: ninguno sale como objetivo."""
    if objeto:
        nombres = [objeto]
        if isinstance(pistas, list):
            nombres.extend(pista.strip() for pista in pistas if isinstance(pista, str) and pista.strip())
        pedido = "Objeto pedido: " + ", ".join(nombres[:8]) + ". Detecta los objetos y marca el pedido."
    else:
        pedido = ("No hay objeto pedido: detecta los %d objetos mas claros, todos con es_objetivo false. "
                  "No marques pared, suelo ni techo, y nombra cada objeto (nada de 'objeto')." % MAX_EN_VIVO)
    return {
        "temperature": 0,
        # La mision pide 6 cajas. En vivo pide 8 y un poco mas de texto.
        "max_tokens": 360 if objeto else 420,
        "messages": [
            {"role": "system", "content": (
                "Eres la vision de un robot movil con una camara al frente. "
                "Detecta los objetos fisicos de la foto y da la caja de cada uno en bbox_2d "
                "[x1,y1,x2,y2] con coordenadas relativas de 0 a 1000. "
                "Marca es_objetivo true solo en el objeto pedido, si de verdad se ve; "
                "un objeto parecido o cercano que no es el pedido va con es_objetivo false. "
                "Incluye tambien los objetos cortados por un borde de la foto: si del objeto pedido "
                "solo se ve una parte, marcalo igual con es_objetivo true y da la caja de esa parte. "
                "Usa etiquetas cortas en espanol. " + (
                    "Como maximo 6 objetos: el pedido si se ve y los mas grandes. " if objeto else
                    "Como maximo %d objetos, los mas claros, sin pared, suelo ni techo. " % MAX_EN_VIVO
                ) +
                "En cada objeto pon confianza, un numero de 0 a 1 de que esa caja sea esa etiqueta. "
                "Responde solo JSON: {\"objetos\":[{\"etiqueta\":\"...\",\"bbox_2d\":[x1,y1,x2,y2],"
                "\"es_objetivo\":false,\"confianza\":0.0}]}"
            )},
            {"role": "user", "content": [
                {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + imagen}},
                {"type": "text", "text": pedido},
            ]},
        ],
    }


FALLAS_MODELO = (OSError, ValueError, KeyError, TypeError, IndexError)


def ver(pedir, cuerpo, intentos=2):
    """Pide y lee la respuesta; un JSON roto o un error pasajero se reintenta una vez.
    Un timeout no se reintenta: el orquestador ya espero demasiado."""
    for intento in range(intentos):
        try:
            return extraer(pedir(cuerpo))
        except TimeoutError:
            raise
        except FALLAS_MODELO:
            if intento == intentos - 1:
                raise


def pedir_modelo(url, cuerpo, timeout=75):
    solicitud = Request(
        url.rstrip("/") + "/v1/chat/completions",
        data=json.dumps(cuerpo).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(solicitud, timeout=timeout) as respuesta:
        datos = json.loads(respuesta.read(1_000_000).decode())
    return datos["choices"][0]["message"]["content"]


def consultar(url, ruta, timeout):
    try:
        with urlopen(url.rstrip("/") + ruta, timeout=timeout) as respuesta:
            if not 200 <= respuesta.status < 300:
                return None
            bruto = respuesta.read(8000)
            if not bruto:
                return {"sano": True}
            datos = json.loads(bruto.decode())
            return datos if isinstance(datos, dict) else None
    except (OSError, ValueError, json.JSONDecodeError):
        return None


def gpu_exigida_lista(exigir, gpu_url):
    if not exigir:
        return True, {"dispositivo": "cpu", "capas_en_gpu": 0, "sano": True}
    estado = consultar(gpu_url, "/salud", 2) if gpu_url else None
    if not estado or not estado.get("sano") or not estado.get("dispositivo"):
        return False, estado or {"sano": False, "detalle": "gpu apagada"}
    if not isinstance(estado.get("capas_en_gpu"), int) or estado["capas_en_gpu"] < 1:
        return False, estado
    return True, estado
