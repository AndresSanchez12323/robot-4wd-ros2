/**
 * El gateway no decide nada: la salud la da el monitor, la mision la lee de la bitacora
 * y las ordenes van al orquestador. PARAR va tambien directo al servicio robot.
 */

const crypto = require("crypto");

const typeDefs = `#graphql
  type Servicio {
    nombre: String!
    sano: Boolean!
    detalle: String!
  }

  type Salud {
    listo: Boolean!
    servicios: [Servicio!]!
  }

  type Paso {
    estado: String!
    detalle: String!
    lugar: String!
    accion: String!
  }

  type Mision {
    estado: String!
    detalle: String!
    lugares: [Int!]!
    nombres: [String!]!
    lugar: String!
    accion: String!
    bitacora: [Paso!]!
  }

  type Caja {
    etiqueta: String!
    x1: Int!
    y1: Int!
    x2: Int!
    y2: Int!
    objetivo: Boolean!
    confianza: Float
  }

  type Celda {
    angulo: Float!
    distancia: Int!
  }

  "Lo ultimo que vio la camara y sintio el LiDAR, y la decision tomada."
  type Percepcion {
    numero: Int!
    objetivo: String!
    imagen: String
    objetos: [Caja!]!
    rumbo: Float
    distancia: Int!
    fuente: String!
    modelo: String!
    accion: String!
    motivo: String!
    radio: Int!
    celdas: [Celda!]!
  }

  type Telemetria {
    conectado: Boolean!
    listo: Boolean!
    permisoMision: Boolean!
    version: String!
    activa: Boolean!
    moviendo: Boolean!
    ultimaParada: String!
    orden: String!
    enlace: Boolean!
    imu: Boolean!
    lidar: Boolean!
    camara: Boolean!
    configurada: Boolean!
    distanciaMinima: Int!
    fps: Float!
    cerca: Boolean!
    frenteLibre: Boolean!
    radio: Int!
    celdas: [Celda!]!
    mando: Boolean!
  }

  type Mando {
    ok: Boolean!
    izq: Int!
    der: Int!
    detalle: String!
  }

  type Lugar {
    id: Int!
    nombre: String!
  }

  type Query {
    salud: Salud!
    mision: Mision!
    percepcion(conImagen: Boolean = false): Percepcion!
    telemetria: Telemetria!
    catalogo: [Lugar!]!
  }

  type Mutation {
    iniciar(texto: String!): Mision!
    parar: Mision!
    mirar(objeto: String!): Percepcion!
    "Control de PS4: velocidad por lado, -140..140 (negativo = reversa). Repetir cada ~120 ms."
    manejar(izq: Int!, der: Int!): Mando!
    soltarMando: Mando!
  }
`;

function tokenValido(recibido, esperado) {
  const izquierda = Buffer.from(String(recibido || ""));
  const derecha = Buffer.from(String(esperado || ""));
  if (derecha.length === 0 || izquierda.length !== derecha.length) return false;
  return crypto.timingSafeEqual(izquierda, derecha);
}

function bearer(authorization) {
  const valor = String(authorization || "");
  return valor.startsWith("Bearer ") ? valor.slice(7) : "";
}

function exigirToken(authorization, esperado) {
  if (!tokenValido(bearer(authorization), esperado)) {
    const error = new Error("token");
    error.extensions = { code: "UNAUTHENTICATED" };
    throw error;
  }
}

function comoMision(datos) {
  const origen = datos && typeof datos === "object" ? datos : {};
  const lugares = Array.isArray(origen.lugares) ? origen.lugares.filter((n) => Number.isInteger(n)) : [];
  const nombres = Array.isArray(origen.nombres) ? origen.nombres.map((n) => String(n)) : [];
  const cruda = Array.isArray(origen.bitacora) ? origen.bitacora.slice(-60) : [];
  const bitacora = cruda.filter((paso) => paso && typeof paso === "object").map((paso) => ({
    estado: String(paso.estado || ""),
    detalle: String(paso.detalle || "").slice(0, 200),
    lugar: String(paso.lugar || ""),
    accion: String(paso.accion || ""),
  }));
  return {
    estado: String(origen.estado || "quieto"),
    detalle: String(origen.detalle || ""),
    lugares,
    nombres,
    lugar: String(origen.lugar || ""),
    accion: String(origen.accion || ""),
    bitacora,
  };
}

function comoSalud(datos) {
  if (!datos || !Array.isArray(datos.servicios)) {
    return { listo: false, servicios: [{ nombre: "monitor", sano: false, detalle: "apagado" }] };
  }
  const servicios = datos.servicios
    .filter((item) => item && typeof item === "object")
    .map((item) => ({
      nombre: String(item.nombre || "?"),
      sano: item.sano === true,
      detalle: String(item.detalle || (item.sano ? "listo" : "apagado")),
    }));
  return { listo: datos.listo === true && servicios.every((item) => item.sano), servicios };
}

function numero(valor, defecto) {
  return typeof valor === "number" && Number.isFinite(valor) ? valor : defecto;
}

function comoCeldas(lista) {
  return (Array.isArray(lista) ? lista : [])
    .filter((c) => Array.isArray(c) && c.length === 2)
    .map(([angulo, distancia]) => ({ angulo: numero(angulo, 0), distancia: Math.round(numero(distancia, 0)) }));
}

function comoPercepcion(datos) {
  const d = datos && typeof datos === "object" ? datos : {};
  const objetos = (Array.isArray(d.objetos) ? d.objetos : [])
    .filter((o) => o && Array.isArray(o.caja) && o.caja.length === 4)
    .map((o) => ({
      etiqueta: String(o.etiqueta || "?"),
      x1: Math.round(numero(o.caja[0], 0)), y1: Math.round(numero(o.caja[1], 0)),
      x2: Math.round(numero(o.caja[2], 0)), y2: Math.round(numero(o.caja[3], 0)),
      objetivo: o.objetivo === true,
      confianza: typeof o.confianza === "number" ? o.confianza : null,
    }));
  return {
    numero: Math.round(numero(d.numero, 0)),
    objetivo: String(d.objetivo || ""),
    imagen: typeof d.imagen === "string" ? d.imagen : null,
    objetos,
    rumbo: typeof d.rumbo === "number" ? d.rumbo : null,
    distancia: Math.round(numero(d.distancia, 0)),
    fuente: String(d.fuente || ""),
    modelo: String(d.modelo || ""),
    accion: String(d.accion || ""),
    motivo: String(d.motivo || ""),
    radio: Math.round(numero(d.radio, 150)),
    celdas: comoCeldas(d.celdas),
  };
}

function comoTelemetria(datos) {
  const d = datos && typeof datos === "object" ? datos : {};
  const e = d.estado && typeof d.estado === "object" ? d.estado : {};
  const l = d.lidar && typeof d.lidar === "object" ? d.lidar : {};
  return {
    conectado: d.conectado === true,
    listo: d.listo === true,
    permisoMision: d.permiso_mision === true,
    version: String(e.version || "-"),
    activa: !!e.activa,
    moviendo: !!e.moviendo,
    ultimaParada: String(e.ultimaParada || "-"),
    orden: String(e.orden || "-"),
    enlace: e.enlace === 1,
    imu: e.imu === 1,
    lidar: e.lidar === 1,
    camara: e.camara === 1,
    configurada: e.configurada === 1,
    distanciaMinima: Math.round(numero(e.minimo, 0)),
    fps: numero(e.fps, 0),
    cerca: l.cerca === true,
    frenteLibre: l.frente_libre === true,
    radio: Math.round(numero(l.radio, numero(e.radio, 150))),
    celdas: comoCeldas(l.celdas),
    mando: d.mando === true,
  };
}

const PWM_MANDO = 140;

function velocidadMando(valor) {
  if (!Number.isInteger(valor) || valor < -PWM_MANDO || valor > PWM_MANDO) throw new Error("velocidad");
  return valor;
}

async function obtenerJson(url, opciones, fetcher) {
  const { timeout, ...resto } = opciones || {};
  const control = new AbortController();
  const reloj = setTimeout(() => control.abort(), timeout || 2500);
  try {
    const respuesta = await fetcher(url, { ...resto, signal: control.signal });
    const texto = await respuesta.text();
    let datos = null;
    if (texto) {
      try { datos = JSON.parse(texto); } catch (_error) { datos = null; }
    }
    return { ok: respuesta.ok, status: respuesta.status, datos };
  } catch (_error) {
    return { ok: false, status: 0, datos: null };
  } finally {
    clearTimeout(reloj);
  }
}

function crearResolvers(env, fetcher) {
  const token = env.TOKEN || "";
  const destino = {
    monitor: (env.MONITOR_URL || "").replace(/\/$/, ""),
    bitacora: (env.BITACORA_URL || "").replace(/\/$/, ""),
    orquestador: (env.ORQUESTADOR_URL || "").replace(/\/$/, ""),
    robot: (env.ROBOT_URL || "").replace(/\/$/, ""),
    catalogo: (env.CATALOGO_URL || "").replace(/\/$/, ""),
  };
  const conToken = { Authorization: "Bearer " + token };
  const haciaOrquestador = { "X-Entrada": "graphql", ...conToken };

  async function consultarSalud() {
    const respuesta = await obtenerJson(destino.monitor + "/salud", { timeout: 4000 }, fetcher);
    return comoSalud(respuesta.datos);
  }

  async function leerMision() {
    const respuesta = await obtenerJson(destino.bitacora + "/mision", { headers: conToken, timeout: 2500 }, fetcher);
    if (!respuesta.ok || !respuesta.datos) {
      return comoMision({ estado: "detenida", detalle: "No pude leer la bitacora" });
    }
    return comoMision(respuesta.datos);
  }

  async function leerPercepcion(conImagen) {
    const ruta = destino.bitacora + "/percepcion" + (conImagen ? "?imagen=1" : "");
    const respuesta = await obtenerJson(ruta, { headers: conToken, timeout: 4000 }, fetcher);
    return comoPercepcion(respuesta.ok ? respuesta.datos : null);
  }

  return {
    Query: {
      salud: () => consultarSalud(),
      mision: () => leerMision(),
      percepcion: (_padre, args, contexto) => {
        exigirToken(contexto.authorization, token);
        return leerPercepcion(!!args.conImagen);
      },
      telemetria: async (_padre, _args, contexto) => {
        exigirToken(contexto.authorization, token);
        const respuesta = await obtenerJson(destino.robot + "/telemetria", { headers: conToken, timeout: 2500 }, fetcher);
        return comoTelemetria(respuesta.ok ? respuesta.datos : null);
      },
      catalogo: async () => {
        if (!destino.catalogo) return [];
        const respuesta = await obtenerJson(destino.catalogo + "/catalogo", { headers: conToken, timeout: 2500 }, fetcher);
        const lista = respuesta.ok && respuesta.datos && Array.isArray(respuesta.datos.catalogo) ? respuesta.datos.catalogo : [];
        return lista.filter((l) => l && Number.isInteger(l.id)).map((l) => ({ id: l.id, nombre: String(l.nombre || "") }));
      },
    },
    Mutation: {
      iniciar: async (_padre, args, contexto) => {
        exigirToken(contexto.authorization, token);
        const texto = typeof args.texto === "string" ? args.texto.trim() : "";
        if (!texto || texto.length > 500) {
          throw new Error("texto");
        }
        const salud = await consultarSalud();
        if (!salud.listo) {
          const faltan = salud.servicios.filter((servicio) => !servicio.sano).map((servicio) => servicio.nombre);
          throw new Error("Faltan servicios: " + faltan.join(", "));
        }
        const respuesta = await obtenerJson(destino.orquestador + "/api/mision", {
          method: "POST",
          headers: { ...haciaOrquestador, "Content-Type": "application/json" },
          body: JSON.stringify({ texto }),
          timeout: 4000,
        }, fetcher);
        if (!respuesta.ok) {
          const detalle = respuesta.datos && respuesta.datos.detalle ? respuesta.datos.detalle : "mision rechazada";
          throw new Error(detalle);
        }
        return leerMision();
      },
      mirar: async (_padre, args, contexto) => {
        exigirToken(contexto.authorization, token);
        const objeto = typeof args.objeto === "string" ? args.objeto.trim() : "";
        if (!objeto || objeto.length > 40) throw new Error("objeto");
        const respuesta = await obtenerJson(destino.orquestador + "/api/mirar", {
          method: "POST",
          headers: { ...haciaOrquestador, "Content-Type": "application/json" },
          body: JSON.stringify({ objeto }),
          timeout: 95000,
        }, fetcher);
        if (!respuesta.ok) {
          throw new Error(respuesta.datos && respuesta.datos.detalle ? respuesta.datos.detalle : "no pude mirar");
        }
        return leerPercepcion(true);
      },
      manejar: async (_padre, args, contexto) => {
        exigirToken(contexto.authorization, token);
        const izq = velocidadMando(args.izq);
        const der = velocidadMando(args.der);
        const respuesta = await obtenerJson(destino.orquestador + "/api/manual", {
          method: "POST",
          headers: { ...haciaOrquestador, "Content-Type": "application/json" },
          body: JSON.stringify({ izq, der }),
          timeout: 2500,
        }, fetcher);
        const detalle = respuesta.datos && respuesta.datos.detalle ? String(respuesta.datos.detalle) : "";
        return { ok: respuesta.ok, izq, der, detalle: respuesta.ok ? "manual" : detalle || "mando rechazado" };
      },
      soltarMando: async (_padre, _args, contexto) => {
        exigirToken(contexto.authorization, token);
        const respuesta = await obtenerJson(destino.orquestador + "/api/manual/soltar", {
          method: "POST", headers: haciaOrquestador, timeout: 2500,
        }, fetcher);
        return { ok: respuesta.ok, izq: 0, der: 0, detalle: "mando suelto" };
      },
      parar: async (_padre, _args, contexto) => {
        exigirToken(contexto.authorization, token);
        await Promise.all([
          obtenerJson(destino.orquestador + "/api/parar", {
            method: "POST", headers: haciaOrquestador, timeout: 2500,
          }, fetcher),
          obtenerJson(destino.robot + "/orden", {
            method: "POST",
            headers: { ...conToken, "Content-Type": "application/json" },
            body: JSON.stringify({ accion: "parar" }),
            timeout: 2500,
          }, fetcher),
        ]);
        return leerMision();
      },
    },
  };
}

module.exports = { typeDefs, crearResolvers, tokenValido, bearer, comoMision, comoSalud, comoPercepcion, comoTelemetria };
