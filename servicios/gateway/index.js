/** Puerta GraphQL. La pagina y las consultas entran por aqui; los demas servicios no se publican.
 *
 * La pagina pide iniciar sesion (USUARIOS). Los scripts y las pruebas pueden seguir usando
 * "Authorization: Bearer <TOKEN>". El TOKEN nunca llega al navegador.
 */

const express = require("express");
const { ApolloServer } = require("@apollo/server");
const { expressMiddleware } = require("@as-integrations/express4");
const fs = require("fs");
const path = require("path");
const { typeDefs, crearResolvers, tokenValido, bearer } = require("./resolvers");
const acceso = require("./acceso");

const PUERTO = Number(process.env.PUERTO || 4000);
const TOKEN = process.env.TOKEN || "";
const USUARIOS = acceso.leerUsuarios(process.env.USUARIOS);
const LLAVE = acceso.llaveDe(TOKEN);
const SEGURA = process.env.COOKIE_SEGURA === "1";
const GRAPHQL_REMOTO = process.env.GRAPHQL_REMOTO;
// En la nube todo corre en AWS menos el robot, que sigue en el Victus junto al carro.
const EN_NUBE = process.env.EN_NUBE === "1";
const AWS_NUBE = "['gateway','orquestador','monitor','catalogo','bitacora','vla','llm','vlm','gpu','detector','puente']";

const pagina = fs.readFileSync(path.join(__dirname, "pagina.html"), "utf8")
  .replace("/*AWS*/['llm', 'vlm', 'gpu']", EN_NUBE ? AWS_NUBE : "['llm', 'vlm', 'gpu']")
  .replace("/*VIDEO_LOCAL*/''", () => JSON.stringify(process.env.VIDEO_LOCAL_URL || "").replace(/</g, "\\u003c"));
const entrar = fs.readFileSync(path.join(__dirname, "entrar.html"), "utf8");

function sesion(req) {
  return acceso.leerSesion(acceso.leerCookie(req.headers.cookie), LLAVE, USUARIOS);
}

function sinCache(res) {
  res.set("Cache-Control", "no-store");
}

async function main() {
  const destinos = GRAPHQL_REMOTO ? [] : ["ORQUESTADOR_URL", "MONITOR_URL", "BITACORA_URL", "ROBOT_URL"];
  const faltan = destinos.filter((nombre) => !process.env[nombre]);
  if (!TOKEN || faltan.length) {
    throw new Error("Faltan TOKEN o " + faltan.join(", "));
  }
  if (!USUARIOS.size) {
    console.warn("USUARIOS vacio: nadie puede entrar a la pagina (solo Bearer TOKEN).");
  }
  const app = express();
  app.disable("x-powered-by");
  if (process.env.CONFIAR_PROXY === "1") app.set("trust proxy", 1);
  const limitador = new acceso.Limitador();

  app.get("/salud", (_req, res) => {
    sinCache(res);
    res.json({ servicio: "gateway", sano: true, detalle: "GraphQL listo" });
  });

  app.get("/entrar", (req, res) => {
    sinCache(res);
    if (sesion(req)) return res.redirect(303, "/");
    res.type("html").send(entrar);
  });

  app.post("/entrar", express.urlencoded({ extended: false, limit: "2kb" }), (req, res) => {
    sinCache(res);
    const ip = req.ip || "?";
    if (limitador.bloqueado(ip)) return res.redirect(303, "/entrar?error=bloqueado");
    const usuario = req.body && req.body.usuario;
    if (!acceso.claveValida(USUARIOS, usuario, req.body && req.body.clave)) {
      limitador.fallo(ip);
      return res.redirect(303, "/entrar?error=clave");
    }
    limitador.exito(ip);
    res.set("Set-Cookie", acceso.cookieSesion(acceso.crearSesion(usuario, LLAVE), SEGURA));
    res.redirect(303, "/");
  });

  app.post("/salir", (_req, res) => {
    sinCache(res);
    res.set("Set-Cookie", acceso.cookieBorrada(SEGURA));
    res.redirect(303, "/entrar");
  });

  app.get("/", (req, res) => {
    sinCache(res);
    const usuario = sesion(req);
    if (!usuario) return res.redirect(303, "/entrar");
    res.type("html").send(pagina.replace("__USUARIO__", usuario.replace(/[^a-z0-9._-]/gi, "")));
  });

  // Sin sesion ni Bearer TOKEN no se llega a GraphQL (ni a su explorador).
  app.use("/graphql", (req, res, next) => {
    req.usuario = sesion(req);
    if (req.usuario || tokenValido(bearer(req.headers.authorization), TOKEN)) return next();
    sinCache(res);
    res.status(401).json({ errors: [{ message: "sesion", extensions: { code: "UNAUTHENTICATED" } }] });
  });
  app.use("/graphql", express.json({ limit: "32kb" }));
  if (GRAPHQL_REMOTO) {
    const remoto = new URL(GRAPHQL_REMOTO);
    if (remoto.protocol !== "https:") throw new Error("GRAPHQL_REMOTO requiere HTTPS");
    app.post("/graphql", async (req, res) => {
      sinCache(res);
      if (!req.is("application/json")) return res.status(415).json({ errors: [{ message: "Se requiere JSON" }] });
      try {
        const respuesta = await fetch(remoto, {
          method: "POST",
          headers: { Authorization: "Bearer " + TOKEN, "Content-Type": "application/json" },
          body: JSON.stringify(req.body),
          redirect: "error",
          signal: AbortSignal.timeout(105_000),
        });
        res.status(respuesta.status).type("json").send(await respuesta.text());
      } catch {
        res.status(502).json({ errors: [{ message: "El gateway de AWS no responde" }] });
      }
    });
  } else {
    const server = new ApolloServer({ typeDefs, resolvers: crearResolvers(process.env, fetch), introspection: !EN_NUBE });
    await server.start();
    app.use("/graphql", expressMiddleware(server, {
      context: async ({ req }) => ({
        authorization: req.usuario ? "Bearer " + TOKEN : req.headers.authorization || "",
      }),
    }));
  }
  app.listen(PUERTO, "0.0.0.0", () => {
    console.log("Panel listo en http://localhost:" + PUERTO + "/ (usuarios: " + USUARIOS.size + ")");
  });
}

if (require.main === module) {
  main().catch((error) => {
    console.error(error.message);
    process.exit(1);
  });
}
