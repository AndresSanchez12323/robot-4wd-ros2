/** Inicio de sesion del panel: usuarios con clave scrypt y cookie firmada con HMAC.
 *
 * USUARIOS = "ana:<sal hex>:<hash hex>,luis:..."  (se genera con: node crear-usuario.js ana)
 * La cookie lleva "usuario.vence" firmado; no hay estado en memoria, asi que sobrevive a un
 * reinicio del contenedor. La llave de firma sale del TOKEN, que nunca llega al navegador.
 */

const crypto = require("crypto");

const DURACION_MS = 12 * 60 * 60 * 1000;
const NOMBRE_COOKIE = "sesion";
const LARGO_HASH = 32;
const COSTO = { N: 16384, r: 8, p: 1, maxmem: 64 * 1024 * 1024 };

function hashClave(clave, sal = crypto.randomBytes(16)) {
  const hash = crypto.scryptSync(String(clave), sal, LARGO_HASH, COSTO);
  return sal.toString("hex") + ":" + hash.toString("hex");
}

function leerUsuarios(texto) {
  const usuarios = new Map();
  for (const linea of String(texto || "").split(/[,\n]/)) {
    const partes = linea.trim().split(":");
    if (partes.length !== 3) continue;
    const [nombre, sal, hash] = partes;
    if (/^[a-z0-9._-]{2,32}$/i.test(nombre) && /^[0-9a-f]{32}$/i.test(sal) && /^[0-9a-f]{64}$/i.test(hash)) {
      usuarios.set(nombre.toLowerCase(), { sal: Buffer.from(sal, "hex"), hash: Buffer.from(hash, "hex") });
    }
  }
  return usuarios;
}

// Usuario inexistente: se calcula igual un hash para no delatar quien existe por el tiempo.
const FALSO = { sal: Buffer.alloc(16), hash: Buffer.alloc(LARGO_HASH) };

function claveValida(usuarios, nombre, clave) {
  if (typeof nombre !== "string" || typeof clave !== "string" || clave.length > 200) return false;
  const usuario = usuarios.get(nombre.trim().toLowerCase());
  const datos = usuario || FALSO;
  const calculado = crypto.scryptSync(clave, datos.sal, LARGO_HASH, COSTO);
  return crypto.timingSafeEqual(calculado, datos.hash) && Boolean(usuario);
}

function llaveDe(token) {
  return crypto.createHmac("sha256", String(token)).update("sesion-panel").digest();
}

function firmar(cuerpo, llave) {
  return crypto.createHmac("sha256", llave).update(cuerpo).digest("base64url");
}

function crearSesion(nombre, llave, ahora = Date.now()) {
  const cuerpo = Buffer.from(nombre.trim().toLowerCase()).toString("base64url") + "." + (ahora + DURACION_MS);
  return cuerpo + "." + firmar(cuerpo, llave);
}

function leerSesion(valor, llave, usuarios, ahora = Date.now()) {
  const partes = String(valor || "").split(".");
  if (partes.length !== 3) return null;
  const cuerpo = partes[0] + "." + partes[1];
  const esperada = Buffer.from(firmar(cuerpo, llave));
  const recibida = Buffer.from(partes[2]);
  if (esperada.length !== recibida.length || !crypto.timingSafeEqual(esperada, recibida)) return null;
  const vence = Number(partes[1]);
  if (!Number.isFinite(vence) || vence < ahora) return null;
  const nombre = Buffer.from(partes[0], "base64url").toString();
  // Si se borra el usuario de USUARIOS, su cookie deja de servir en el siguiente despliegue.
  return usuarios.has(nombre) ? nombre : null;
}

function leerCookie(cabecera, nombre = NOMBRE_COOKIE) {
  for (const parte of String(cabecera || "").split(";")) {
    const i = parte.indexOf("=");
    if (i > 0 && parte.slice(0, i).trim() === nombre) return parte.slice(i + 1).trim();
  }
  return "";
}

function cookieSesion(valor, segura) {
  const atributos = ["Path=/", "HttpOnly", "SameSite=Strict", "Max-Age=" + Math.floor(DURACION_MS / 1000)];
  if (segura) atributos.push("Secure");
  return NOMBRE_COOKIE + "=" + valor + "; " + atributos.join("; ");
}

function cookieBorrada(segura) {
  return NOMBRE_COOKIE + "=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0" + (segura ? "; Secure" : "");
}

/** 5 fallos seguidos desde una IP la bloquean 5 minutos. */
class Limitador {
  constructor(maximo = 5, bloqueoMs = 5 * 60 * 1000) {
    this.maximo = maximo;
    this.bloqueoMs = bloqueoMs;
    this.fallos = new Map();
  }

  bloqueado(ip, ahora = Date.now()) {
    const dato = this.fallos.get(ip);
    return Boolean(dato && dato.hasta > ahora);
  }

  fallo(ip, ahora = Date.now()) {
    const dato = this.fallos.get(ip) || { cuenta: 0, hasta: 0 };
    dato.cuenta += 1;
    if (dato.cuenta >= this.maximo) {
      dato.hasta = ahora + this.bloqueoMs;
      dato.cuenta = 0;
    }
    this.fallos.set(ip, dato);
    if (this.fallos.size > 5000) this.fallos.clear();
  }

  exito(ip) {
    this.fallos.delete(ip);
  }
}

module.exports = {
  hashClave, leerUsuarios, claveValida, llaveDe, crearSesion, leerSesion,
  leerCookie, cookieSesion, cookieBorrada, Limitador, DURACION_MS,
};
