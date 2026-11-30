# Misión por servicios

El carro sigue con el firmware 1.6. Estos programas deciden a dónde ir. Cada uno vive en su contenedor. La página y las consultas entran solo por el gateway GraphQL. Si uno no responde, la consulta falla y el carro no se mueve.

La prueba se hace en el Victus de Edwin, porque ahí Docker puede ver la NVIDIA. El LLM no corre en el Victus: se publica con `compose.nube.yaml` en un servidor y el Victus lo llama por `LLM_URL`.

## Qué hay

Cada microservicio hace una sola cosa. Ninguno guarda lo que es de otro.

| Servicio | Dónde | Qué hace | Si se apaga |
|---|---|---|---|
| `gateway` | Victus, puerto 4000 | Única puerta: GraphQL y la página | La página queda sin respuesta y el monitor lo marca: el carro para |
| `orquestador` | Victus | La saga: frase → lugares → mirar → decidir → mover | El servicio robot deja de recibir permiso y para el carro en 1,5 s |
| `monitor` | Victus | Revisa la salud de todos **en paralelo** | El orquestador no puede confirmar la salud y para el carro |
| `catalogo` | Victus | Lugares, pistas y reconocimiento de nombres | No hay lugares que pedir: el carro para |
| `bitacora` | Victus | Estado de la misión y lista de decisiones | No hay marcha sin registro: el carro para |
| `robot` | Victus | Único que habla con el ESP32-S3 (estado, foto, órdenes) | Nadie consulta `/estado` y el firmware corta en 1,2 s |
| `vla` | Victus | Une la caja de la cámara con el LiDAR y elige la acción | No sale la siguiente acción: el carro para |
| `llm` | AWS (o nube) | Convierte la frase en lugares u objetos libres («tengo sed» → gaseosa o botella) | El carro no arranca; si ya iba, para |
| `vlm` | AWS (o Victus) | Detecta todos los objetos de la foto con su caja y marca el pedido | El carro para |
| `gpu` | AWS (o Victus) | Confirma que la NVIDIA está en uso | El VLM sale en rojo y el carro para |
| Robot | las dos placas | Firmware 1.6 | No hay movimiento |

Tres protecciones hacen que el carro no se mueva si falta cualquiera:

1. **Vigilante.** Durante la misión, el orquestador pregunta al monitor cada segundo. Con dos revisiones malas seguidas para el carro y anota en la bitácora qué servicio se apagó.
2. **Permiso de hombre muerto.** El servicio robot solo acepta órdenes de movimiento mientras el orquestador renueve el permiso, cada 0,4 s. Si deja de renovarlo, el permiso vence a los 1,5 s y el robot manda parar. Si el carro se mueve sin permiso, también lo para.
3. **Firmware.** Si el servicio robot se apaga, nadie consulta `/estado` y el S3 corta los motores en 1,2 s.

PARAR en la página va a la vez al orquestador y al servicio robot, así que funciona aunque el orquestador esté caído. Mientras corre el servicio robot, la página propia del carro (`192.168.4.1`) no debe usarse para ARRANCAR: el robot lo detendría por no tener permiso.

El catálogo está en `catalogo/catalogo.json` y lo sirve el servicio `catalogo`. Los lugares de clase siguen primero: cocina 1, baño 2, garaje 3 y salida 4. «Me quiero lavar los dientes» tiene que salir como baño. «Ve a la cocina, al baño y al garaje» tiene que salir `1 2 3`.

Para ensayar sin armar una cocina se agregaron objetos, con números nuevos: gaseosa 5, celular 6, bolsa 7, gafas 8, botella 9, libro 10, llaves 11, zapato 12, silla 13, mesa 14, pelota 15 y mochila 16. «Quiero la gaseosa» sale como 5. «Ve a la gaseosa, al celular y a la bolsa» sale `5 6 7`. «Ve al bolso» también sale como bolsa, 7.

En un salón de universidad se pueden pedir, además: cuaderno 17, lápiz 18, esfero 19, borrador 20, marcador 21, cartuchera 22, computador 23, audífonos 24, cargador 25, carnet 26, regla 27 y reloj 28. «Ve al cuaderno» sale como 17. «Ve al reloj» sale como 28. «Ve a la mochila y al computador» sale `16 23`.

## Cómo encuentra el objeto

En AWS corre **Qwen3-VL-30B-A3B-Instruct** (Q4_K_M, en la L4 de 24 GB). Reemplaza al modelo de 2B, que no cabe bien en la RTX 3050. El mismo modelo atiende al LLM y al VLM.

1. **LLM.** Entiende la frase. Si el objeto no está en el catálogo, igual lo acepta como nombre libre («ve al peluche»).
2. **VLM (detección).** Pide al modelo todas las cajas `bbox_2d` de la foto, en escala 0-1000, y cuál es la del objeto pedido. La página las dibuja con su nombre; la del objetivo sale en verde con ★.
3. **VLA (fusión cámara + LiDAR).**
   - El centro de la caja da el rumbo: `(0,5 − centro) × CAMARA_CAMPO_GRADOS`.
   - El LiDAR da la distancia real: el eco más cercano dentro del ancho de la caja.
   - Con el rumbo gira el tiempo justo; con la distancia avanza y para a 290 mm (radio 150 + 140).
   - Si la cámara pierde el objeto porque está muy cerca o salió del cuadro, sigue el último rumbo con el LiDAR hasta 3 pasos, mientras siga habiendo algo a la distancia esperada.
   - Un objeto bajo que el LiDAR no alcanza cuenta como llegada cuando su caja es grande y toca el borde de abajo de la foto.

**Calibrar el campo de visión.** En `.env`, `CAMARA_CAMPO_GRADOS` vale 60 por defecto. Para comprobarlo, se pone un objeto en el borde izquierdo de la foto (botón «Detectar sin moverse»). En el radar, la línea del objetivo tiene que caer sobre el eco del LiDAR. Si cae más adentro, el valor es mayor que 60; si cae más afuera, es menor.

## La página

`http://localhost:4000/` reúne todo en una sola pantalla, que también se adapta al celular:

- **Misión:** la frase, el botón IR, los lugares del catálogo y los pasos de la ruta.
- **Visión:** la última foto con las cajas detectadas, y el botón «Detectar sin moverse» (mutación `mirar`), que prueba el modelo sin mover el carro.
- **Radar LiDAR:** los ecos a 1, 2 y 4 m, el cono de la cámara y la línea del rumbo del objetivo.
- **Telemetría** del carro, la **salud de cada microservicio** (marcado AWS o Victus) y la lista de decisiones.
- **PARAR** está siempre a la vista.

## Antes de arrancar los contenedores

1. En el S3, cargar otra vez `navegacion_autonoma/s3_integral/s3_integral.ino`. El DevKit que ya acepta PWM 140 no cambia. La cámara queda en 800×600. La página del carro debe seguir diciendo Versión 1.6 y, además, que acepta misiones del orquestador. Antes de cada foto el orquestador detiene el carro, mira y recién ahí lo mueve. Si ve el objeto pedido al frente, lo confirma y avanza hasta quedar cerca. Una silla u otro objeto cercano no cuenta como llegada. Mientras no lo confirme, explora con el esquive del LiDAR y no va derecho contra lo que tenga delante.
2. Confirmar en `http://192.168.4.1/` el frente, el radio 150 mm y que los ángulos crecen hacia la izquierda.
3. El Victus entra a Lamborgini, con la clave `andresx3`, y conserva internet por cable o por el celular. Sin internet el LLM de la nube sale apagado y el carro no se mueve.
4. Copiar `.env.example` a `.env`. Cambiar `TOKEN` y poner en `LLM_URL` la dirección pública del contenedor de la nube. El mismo token va en los dos sitios.
5. Instalar en el Victus el driver NVIDIA, Docker Desktop con WSL2 y el acceso de los contenedores a la GPU. Esta comprobación tiene que mostrar la tarjeta:

```powershell
docker run --rm --gpus all nvidia/cuda:12.4.1-base-ubuntu22.04 nvidia-smi
```

6. Bajar los modelos a la carpeta `MODELOS_DIR`:
   - `llm.gguf`: Qwen2.5 1.5B Instruct, archivo `qwen2.5-1.5b-instruct-q4_k_m.gguf`
   - `Qwen3VL-2B-Instruct-Q4_K_M.gguf` y `mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf` para la cámara

## Nube

En el servidor, desde esta carpeta:

```bash
docker compose -f compose.nube.yaml up -d --build
```

Queda publicado el LLM para que el gateway del Victus lo llame. El navegador no usa esa dirección. Para la demostración se apaga ese contenedor y la página del Victus debe mostrar el LLM en rojo, con el carro quieto.

## Victus

Desde esta carpeta, con el `.env` ya escrito:

```powershell
docker compose --profile modelos up -d --build
```

Abrir `http://localhost:4000/`. La página pide el token una vez y solo habla con `/graphql`. También se puede abrir `http://localhost:4000/graphql` y lanzar la consulta `iniciar`. Los servicios tienen que decir LISTO. Recién ahí se escribe la frase y se pulsa IR.

Para la demostración, con una misión en marcha, apagar cualquier servicio detiene el carro en pocos segundos:

```powershell
docker compose stop vla          # o gateway, orquestador, monitor, catalogo, bitacora, robot, vlm, gpu
docker compose start vla         # vuelve; hay que pedir la misión otra vez
```

La bitácora de la página dice cuál se apagó, por ejemplo «Se apago: vla». Parar el LLM de la nube impide empezar y también detiene una marcha que ya iba.

Si todavía no hay servidor, el mismo LLM puede correr en el Victus solo para ensayar, con `LLM_URL=http://llm:8080` y:

```powershell
docker compose --profile llm-local --profile modelos up -d --build
```

Ese modo no cumple la parte de la nube. La entrega usa `compose.nube.yaml`.

## Lo que no hace solo

Estas pruebas de PC no mueven el carro:

```bash
python3 pruebas/test_servicios.py
python3 pruebas/test_apagar.py      # levanta todos los servicios y apaga cada uno en plena marcha
node --test gateway/resolvers.test.js
```

`test_apagar.py` arranca los mismos `app.py` e `index.js` de los contenedores, con un carro y un modelo simulados. Necesita `npm ci` en `gateway/` para incluir el gateway. Comprueba que, con todo encendido, el carro sigue buscando, y que al apagar cada uno de los nueve servicios no vuelve a recibir órdenes de movimiento.

El carro, con los motores sin alimentación, se comprueba en `navegacion_autonoma` con `python3 pruebas/verificar.py`. Después hace falta la prueba en el piso, con PARAR a mano: una frase hacia una gaseosa, la secuencia cocina-baño-garaje y apagar cada servicio.
