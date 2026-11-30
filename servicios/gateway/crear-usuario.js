/** Genera la linea de un usuario para USUARIOS. La clave se escribe sin que se vea.
 *
 *   node gateway/crear-usuario.js ana
 *   -> ana:<sal>:<hash>      (separar varios usuarios con coma)
 */

const readline = require("readline");
const { hashClave } = require("./acceso");

const nombre = (process.argv[2] || "").trim().toLowerCase();
if (!/^[a-z0-9._-]{2,32}$/.test(nombre)) {
  console.error("Uso: node crear-usuario.js <usuario>   (2-32 letras, numeros, . _ -)");
  process.exit(1);
}

function preguntar(texto) {
  return new Promise((resolver) => {
    const rl = readline.createInterface({ input: process.stdin, output: process.stdout, terminal: true });
    rl._writeToOutput = (s) => { if (s.startsWith(texto)) process.stdout.write(texto); };
    rl.question(texto, (respuesta) => { rl.close(); process.stdout.write("\n"); resolver(respuesta); });
  });
}

(async () => {
  const clave = process.env.CLAVE || await preguntar("Clave para " + nombre + ": ");
  if (clave.length < 10) {
    console.error("La clave debe tener al menos 10 caracteres.");
    process.exit(1);
  }
  console.log(nombre + ":" + hashClave(clave));
})();
