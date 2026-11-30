const test = require("node:test");
const assert = require("node:assert/strict");
const { crearResolvers, tokenValido, comoSalud } = require("./resolvers");

const env = {
  TOKEN: "secreto",
  MONITOR_URL: "http://monitor",
  BITACORA_URL: "http://bitacora",
  ORQUESTADOR_URL: "http://orquestador",
  ROBOT_URL: "http://robot",
};

function json(ok, datos, status) {
  return {
    ok, status: status || (ok ? 200 : 503),
    text: async () => JSON.stringify(datos),
  };
}

function salud(apagado) {
  const servicios = ["gateway", "orquestador", "catalogo", "bitacora", "llm", "vlm", "vla", "robot", "monitor"]
    .map((nombre) => ({ nombre, sano: nombre !== apagado, detalle: nombre === apagado ? "apagado" : "listo" }));
  return { listo: !apagado, faltan: apagado ? [apagado] : [], servicios };
}

test("el token distinto no pasa", () => {
  assert.equal(tokenValido("secreto", "secreto"), true);
  assert.equal(tokenValido("otro", "secreto"), false);
  assert.equal(tokenValido("", "secreto"), false);
});

test("sin monitor no hay nada listo", () => {
  const resultado = comoSalud(null);
  assert.equal(resultado.listo, false);
  assert.equal(resultado.servicios[0].nombre, "monitor");
  assert.equal(comoSalud({ listo: true, servicios: [{ nombre: "vla", sano: false }] }).listo, false);
});

test("si el monitor dice que falta uno, la mision no se pide", async () => {
  const pedidos = [];
  const fetcher = async (url, opciones) => {
    pedidos.push(url + " " + (opciones.method || "GET"));
    if (url === "http://monitor/salud") return json(false, salud("vlm"));
    return json(true, {});
  };
  const resolvers = crearResolvers(env, fetcher);
  const estado = await resolvers.Query.salud();
  assert.equal(estado.listo, false);
  assert.equal(estado.servicios.find((s) => s.nombre === "vlm").sano, false);
  await assert.rejects(
    () => resolvers.Mutation.iniciar(null, { texto: "ve a la gaseosa" }, { authorization: "Bearer secreto" }),
    /Faltan servicios: vlm/,
  );
  assert.equal(pedidos.some((p) => p.includes("/api/mision")), false);
});

test("con todos listos la orden sale hacia el orquestador y la mision se lee de la bitacora", async () => {
  let cuerpo = "";
  const fetcher = async (url, opciones) => {
    if (url === "http://monitor/salud") return json(true, salud(""));
    if (url === "http://orquestador/api/mision") {
      cuerpo = opciones.body;
      assert.equal(opciones.headers["X-Entrada"], "graphql");
      return json(true, { sano: true }, 202);
    }
    if (url === "http://bitacora/mision") {
      assert.equal(opciones.headers.Authorization, "Bearer secreto");
      return json(true, { estado: "en_marcha", detalle: "Buscando gaseosa", lugares: [5], nombres: ["gaseosa"], lugar: "gaseosa", accion: "explorar" });
    }
    throw new Error("no esperado " + url);
  };
  const resolvers = crearResolvers(env, fetcher);
  const mision = await resolvers.Mutation.iniciar(null, { texto: "ve a la gaseosa" }, { authorization: "Bearer secreto" });
  assert.equal(cuerpo, JSON.stringify({ texto: "ve a la gaseosa" }));
  assert.equal(mision.nombres[0], "gaseosa");
  assert.deepEqual(mision.bitacora, []);
  await assert.rejects(
    () => resolvers.Mutation.iniciar(null, { texto: "ve a la gaseosa" }, { authorization: "Bearer otro" }),
    /token/,
  );
});

test("PARAR llega al carro aunque el orquestador este apagado", async () => {
  const pedidos = [];
  const fetcher = async (url, opciones) => {
    pedidos.push(url);
    if (url === "http://orquestador/api/parar") throw new Error("apagado");
    if (url === "http://robot/orden") {
      assert.equal(opciones.body, JSON.stringify({ accion: "parar" }));
      return json(true, { sano: true });
    }
    return json(true, { estado: "detenida" });
  };
  const resolvers = crearResolvers(env, fetcher);
  const mision = await resolvers.Mutation.parar(null, {}, { authorization: "Bearer secreto" });
  assert.ok(pedidos.includes("http://robot/orden"));
  assert.equal(mision.estado, "detenida");
});
