const test = require("node:test");
const assert = require("node:assert");
const acceso = require("./acceso");

const LLAVE = acceso.llaveDe("token-de-prueba");
const USUARIOS = acceso.leerUsuarios("ana:" + acceso.hashClave("clave-de-ana-123") + ", roto:xx:yy");

test("la clave correcta entra y la incorrecta no", () => {
  assert.equal(USUARIOS.size, 1);
  assert.ok(acceso.claveValida(USUARIOS, "ana", "clave-de-ana-123"));
  assert.ok(acceso.claveValida(USUARIOS, " ANA ", "clave-de-ana-123"));
  assert.ok(!acceso.claveValida(USUARIOS, "ana", "otra"));
  assert.ok(!acceso.claveValida(USUARIOS, "luis", "clave-de-ana-123"));
  assert.ok(!acceso.claveValida(USUARIOS, "ana", undefined));
  assert.ok(!acceso.claveValida(USUARIOS, ["ana"], "clave-de-ana-123"));
});

test("la sesion firmada vale 12 h y no se puede falsificar", () => {
  const ahora = 1_000_000;
  const sesion = acceso.crearSesion("ana", LLAVE, ahora);
  assert.equal(acceso.leerSesion(sesion, LLAVE, USUARIOS, ahora + 1000), "ana");
  assert.equal(acceso.leerSesion(sesion, LLAVE, USUARIOS, ahora + acceso.DURACION_MS + 1), null);
  assert.equal(acceso.leerSesion(sesion, acceso.llaveDe("otro"), USUARIOS, ahora), null);
  const [nombre, , firma] = sesion.split(".");
  assert.equal(acceso.leerSesion(nombre + "." + (ahora + 9e12) + "." + firma, LLAVE, USUARIOS, ahora), null);
  const luis = acceso.crearSesion("luis", LLAVE, ahora);
  assert.equal(acceso.leerSesion(luis, LLAVE, USUARIOS, ahora), null, "usuario borrado");
  assert.equal(acceso.leerSesion("basura", LLAVE, USUARIOS, ahora), null);
});

test("cookie HttpOnly, SameSite y Secure en la nube", () => {
  const cookie = acceso.cookieSesion("v", true);
  for (const parte of ["HttpOnly", "SameSite=Strict", "Secure", "Path=/"]) assert.ok(cookie.includes(parte), parte);
  assert.ok(!acceso.cookieSesion("v", false).includes("Secure"));
  assert.equal(acceso.leerCookie("a=1; sesion=abc.def.ghi; b=2"), "abc.def.ghi");
  assert.equal(acceso.leerCookie("a=1"), "");
});

test("5 fallos bloquean la IP 5 minutos", () => {
  const limitador = new acceso.Limitador();
  for (let i = 0; i < 4; i++) limitador.fallo("1.2.3.4", 0);
  assert.ok(!limitador.bloqueado("1.2.3.4", 0));
  limitador.fallo("1.2.3.4", 0);
  assert.ok(limitador.bloqueado("1.2.3.4", 1000));
  assert.ok(!limitador.bloqueado("5.6.7.8", 1000));
  assert.ok(!limitador.bloqueado("1.2.3.4", 5 * 60 * 1000 + 1));
});
