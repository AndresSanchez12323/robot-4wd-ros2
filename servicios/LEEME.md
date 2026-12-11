# Misión por servicios

El carro usa el firmware 1.7 (1.6 sirve para las misiones, no para el mando PS4). Estos programas deciden a dónde ir. Cada uno vive en su contenedor. La página y las consultas entran solo por el gateway GraphQL. Si uno no responde, la consulta falla y el carro no se mueve.

Hay dos formas de levantarlo:

- **Con AWS (montaje actual).** En AWS corre todo menos lo que tiene que estar junto al carro: `compose.aws.yaml`, que se despliega solo con cada push a `main`. En el Victus solo quedan `robot`, `detector` (YOLO) y `agente`, con `compose.victus.yaml`.
- **Solo Victus (ensayo).** `compose.yaml` levanta todo en el Victus, porque ahí Docker puede ver la NVIDIA. El LLM se publica aparte con `compose.nube.yaml` y el Victus lo llama por `LLM_URL`; para ensayar sin servidor, se usa el perfil `llm-local`.

## Qué hay

Cada microservicio hace una sola cosa. Ninguno guarda lo que es de otro.

| Servicio | Con AWS (actual) | Solo Victus (ensayo) | Qué hace | Si se apaga |
|---|---|---|---|---|
| `gateway` | AWS (HTTPS) | Victus (4000) | Única puerta: GraphQL, la página y el inicio de sesión | La página queda sin respuesta y el monitor lo marca: el carro para |
| `orquestador` | AWS | Victus | La saga: frase → lugares → mirar → decidir → mover | El servicio robot deja de recibir permiso y para el carro en 1,5 s |
| `monitor` | AWS | Victus | Revisa la salud de todos **en paralelo** | El orquestador no puede confirmar la salud y para el carro |
| `catalogo` | AWS | Victus | Lugares, pistas y reconocimiento de nombres | No hay lugares que pedir: el carro para |
| `bitacora` | AWS | Victus | Estado de la misión y lista de decisiones | No hay marcha sin registro: el carro para |
| `llm` | AWS | Servidor aparte (`compose.nube.yaml`) o perfil `llm-local` | Convierte la frase en lugares u objetos libres («tengo sed» → gaseosa o botella) | El carro no arranca; si ya iba, para |
| `vlm` | AWS | Victus | Detecta todos los objetos de la foto con su caja y marca el pedido | El carro para |
| `gpu` | AWS | Victus | Confirma que la NVIDIA está en uso | El VLM sale en rojo y el carro para |
| `vla` | AWS | Victus | Une la caja de la cámara con el LiDAR y elige la acción | No sale la siguiente acción: el carro para |
| `puente` | AWS | No se usa | Guarda las peticiones de AWS para el `robot` del Victus | El orquestador no renueva el permiso: el robot para el carro en 1,5 s |
| `agente` | Victus | No se usa | Pide a AWS las órdenes por HTTPS saliente y las lleva al `robot` | El orquestador no renueva el permiso: el robot para el carro en 1,5 s |
| `robot` | Victus | Victus | Único que habla con el ESP32-S3 (estado, foto, órdenes) | Nadie consulta `/estado` y el firmware corta en 1,2 s |
| `detector` | Victus | Victus | YOLO-World pequeño: busca rápido el objeto en la foto | Todo lo mira el VLM, que es más lento |
| Robot | las dos placas | las dos placas | Firmware 1.7 | No hay movimiento |

Tres protecciones hacen que el carro no se mueva si falta cualquiera:

1. **Vigilante.** Durante la misión o el manejo con el mando, el orquestador pregunta al monitor cada segundo. Con dos revisiones malas seguidas para el carro y anota en la bitácora qué servicio se apagó.
2. **Permiso de hombre muerto.** El servicio robot solo acepta órdenes de movimiento mientras el orquestador renueve el permiso, cada 0,4 s. Si deja de renovarlo, el permiso vence a los 1,5 s y el robot manda parar. Si el carro se mueve sin permiso, también lo para.
3. **Firmware.** Si el servicio robot se apaga, nadie consulta `/estado` y el S3 corta los motores en 1,2 s.

PARAR en la página va a la vez al orquestador y al servicio robot, así que funciona aunque el orquestador esté caído. Mientras corre el servicio robot, la página propia del carro (`192.168.4.1`) no debe usarse para ARRANCAR: el robot lo detendría por no tener permiso.

El catálogo está en `catalogo/catalogo.json` y lo sirve el servicio `catalogo`. Los lugares de clase siguen primero: cocina 1, baño 2, garaje 3 y salida 4. «Me quiero lavar los dientes» tiene que salir como baño. «Ve a la cocina, al baño y al garaje» tiene que salir `1 2 3`.

Para ensayar sin armar una cocina se agregaron objetos, con números nuevos: gaseosa 5, celular 6, bolsa 7, gafas 8, botella 9, libro 10, llaves 11, zapato 12, silla 13, mesa 14, pelota 15 y mochila 16. «Quiero la gaseosa» sale como 5. «Ve a la gaseosa, al celular y a la bolsa» sale `5 6 7`. «Ve al bolso» también sale como bolsa, 7.

En un salón de universidad se pueden pedir, además: cuaderno 17, lápiz 18, esfero 19, borrador 20, marcador 21, cartuchera 22, computador 23, audífonos 24, cargador 25, carnet 26, regla 27 y reloj 28. «Ve al cuaderno» sale como 17. «Ve al reloj» sale como 28. «Ve a la mochila y al computador» sale `16 23`.

## Cómo encuentra el objeto

En AWS corre **Qwen3-VL-30B-A3B-Instruct** (Q4_K_M, en la L4 de 24 GB). Reemplaza al modelo de 2B, que no cabe bien en la RTX 3050. El mismo modelo atiende al LLM y al VLM. Para que cada foto tarde menos, el servidor usa un solo contexto de 4096, flash attention y como máximo 512 tokens de imagen. El VLM pide como máximo 6 cajas.

YOLO-World pequeño corre en el Victus, junto a la cámara, y hace la búsqueda. La foto se achica a 640 px antes de salir del Victus. En este salón YOLO casi no ve, así que el modelo grande de AWS mira cada foto. Una detección nueva no hace avanzar ni da por llegada hasta que la siguiente foto muestra la caja en un rumbo parecido (±8°). Si la cámara lo pierde, el avance que sale de la memoria sí se ejecuta. La llegada por memoria solo vale cuando esa meta ya quedó fijada. Cada paso guarda qué modelo miró y la confianza de cada caja. El carro gira poco entre medias. Con el objeto a la vista, cada giro es un solo paso corto para que la foto siguiente todavía lo vea. Si el eco de delante cuadra con la caja, va hacia él y no lo rodea. Si lo que tapa el pasillo no cuadra con esa caja, lo rodea y vuelve a mirar. Si hay un eco a menos de radio + 60 mm en el frente o un costado, retrocede antes de girar. La cámara quedó en el brillo de antes; una foto que aun así sale oscura se aclara en el Victus. Una distancia menor que el radio no es llegada: es contacto, y retrocede. Una caja de borde a borde tampoco fija la meta. Si YOLO está apagado, todo lo mira el modelo grande.

Una frase puede pedir algo que no está en la lista, por ejemplo «ve a la persona». El carro lo busca igual. Si la palabra es nueva, queda guardada en el catálogo y aparece en la página la próxima vez.

1. **LLM.** Entiende la frase. Si el objeto no está en el catálogo, igual lo acepta como nombre libre («ve a la persona») y el catálogo guarda esa palabra.
2. **YOLO busca y el VLM confirma.** Los dos devuelven cajas `bbox_2d` en escala 0-1000. La página dibuja la caja que decidió; la del objetivo sale en verde con ★. YOLO no fija la meta: solo la confirmación del modelo grande.
3. **VLA (fusión cámara + LiDAR).**
   - El centro de la caja da el rumbo: `(0,5 − centro) × CAMARA_CAMPO_GRADOS`.
   - El LiDAR da la distancia real: el eco que cuadra con el tamaño de la caja, no el más cercano.
   - Con el rumbo gira el tiempo justo; con la distancia avanza y para a 280 mm (radio 150 + 130), antes de los 230 mm donde el firmware corta el avance. Por debajo del radio no es llegada. Si algo entra en el ancho del carro antes de eso, el LiDAR corta los motores. Un giro con algo a menos de radio + 60 mm, al frente o a un costado, se cambia por retroceso: al pivotar la esquina sale del radio. El esquive de obstáculos sigue frenando antes, a radio + 100.
   - Si el objetivo sale por el borde, el carro da un giro corto para centrarlo. Si lo pierde de vista, hace un barrido de giros cortos para recuperarlo. Para completar la misión de una botella, el orquestador requiere dos capturas consecutivas con la botella identificada y un eco cercano del LiDAR que coincida con su rumbo y tamaño. Un eco lateral puede activar una maniobra de esquive, pero no confirma la llegada.
   - Un objeto bajo que el LiDAR no alcanza cuenta como llegada cuando su caja es grande y toca el borde de abajo de la foto.

**Calibrar el campo de visión.** En `.env`, `CAMARA_CAMPO_GRADOS` vale 60 por defecto. Para comprobarlo, se pone un objeto en el borde izquierdo de la foto (botón «Detectar sin moverse»). En el radar, la línea del objetivo tiene que caer sobre el eco del LiDAR. Si cae más adentro, el valor es mayor que 60; si cae más afuera, es menor.

## La página

`http://localhost:4000/` reúne todo en una sola pantalla, que también se adapta al celular:

- **Misión:** la frase, el botón IR, los lugares del catálogo y los pasos de la ruta.
- **Visión:** la última foto con las cajas detectadas, y el botón «Detectar sin moverse» (mutación `mirar`), que prueba el modelo sin mover el carro.
- **Radar LiDAR:** los ecos a 1, 2 y 4 m, el cono de la cámara y la línea del rumbo del objetivo.
- **Telemetría** del carro, la **salud de cada microservicio** (marcado AWS o Victus) y la lista de decisiones.
- **Mando PS4:** las barras de cada rueda, la presión de R2 y L2 y qué hace cada botón.
- **PARAR** está siempre a la vista.

La página pide usuario y clave (no el token). La sesión dura 12 horas; 5 claves malas seguidas bloquean esa IP 5 minutos. Un usuario nuevo se crea con `node gateway/crear-usuario.js ana`: imprime `ana:<sal>:<hash>`, que se pone en `USUARIOS` (varios separados por coma). Solo se guarda el hash, nunca la clave.

## Panel en línea (AWS)

En AWS corre todo menos el servicio `robot`, que tiene que estar junto al carro. La dirección es fija (IP elástica): **https://54-242-66-75.sslip.io/**. Caddy pide solo el certificado HTTPS.

```
Navegador ──HTTPS──► Caddy ─► gateway ─► orquestador, monitor, llm, vlm, vla...
                        │                         │ "robot" = puente:8080
Victus: agente ─HTTPS──►└─ /puente/* ◄── puente ◄─┘
          │  (el Victus llama a AWS, AWS nunca llama al Victus)
          ▼
        robot ──WiFi──► ESP32-S3
```

El Victus no abre ningún puerto. El **agente** pregunta todo el tiempo a AWS «¿hay algo para el carro?» (long-poll HTTPS, saliente), lo ejecuta en el `robot` local y devuelve la respuesta. Una orden que nadie recogió a tiempo se descarta y nunca llega tarde. Si se corta internet, el orquestador deja de renovar el permiso y el `robot` del Victus para el carro en 1,5 s.

**Despliegue automático:** cualquier push a `main` (tuyo o de un compañero con permiso de escritura en el repo) lanza la acción «Desplegar modelos en AWS». Esta pasa el commit a la EC2, que corre `infra/aws/desplegar.sh` **de ese mismo commit** y, si algo no queda sano, vuelve al commit anterior. Cambiar el propio despliegue también es solo hacer push. Lo único que pide `terraform apply` es `infra/aws/deploy.sh` (el arranque fijo) y la infraestructura.

Usuarios del panel en AWS: `usuarios_panel` en `infra/aws/trading.auto.tfvars` (no se sube) y `terraform apply`. El siguiente despliegue ya los usa.

La página solo está en línea mientras la máquina con GPU esté encendida (entre 0,80 y 1,90 USD por hora según el tipo). La crea un **grupo de Auto Scaling** de una sola máquina: si AWS no tiene capacidad de un tipo de GPU o en una zona, prueba con `g6.xlarge`, luego `g5.xlarge` y luego `g6e.xlarge`, en cualquier zona de us-east-1. Cada máquina nueva toma sola la IP fija y despliega el último `main`, así que la dirección no cambia.

```powershell
# Encender (tarda unos 15 minutos en quedar en línea: instala, descarga el modelo y despliega solo)
aws autoscaling set-desired-capacity --auto-scaling-group-name easo-robot-modelos --desired-capacity 1 --profile bot-trending --region us-east-1
# Apagar (se borra la máquina y su disco: no cobra nada más que la IP fija)
aws autoscaling set-desired-capacity --auto-scaling-group-name easo-robot-modelos --desired-capacity 0 --profile bot-trending --region us-east-1
```

**En el Victus**, con `TOKEN` (el mismo de AWS), `PUENTE_URL=https://54-242-66-75.sslip.io/puente` y `ROBOT_URL=http://192.168.4.1` en `.env`, conectado al WiFi del carro y con internet:

```powershell
docker compose -f compose.victus.yaml up -d --build
docker compose -f compose.victus.yaml logs -f agente     # "puente: conectando a ..."
```

En el panel, la tarjeta `puente` dice «Victus conectado» y `robot` sale LISTO cuando el S3 responde.

Para abrir el panel en el Victus con imágenes directas del ESP32, inicia también el servicio `panel` con `docker compose -f compose.victus.yaml up -d --build panel`. Entra en http://localhost:4000/ con un usuario de `USUARIOS` y pulsa **Ver cámara en vivo**. La vista local actualiza la imagen con capturas consecutivas y se cierra al enviar una misión, activar el mando o pedir una detección. GraphQL y el reconocimiento siguen ejecutándose en AWS.

## Mando PS4

Es un modo aparte. **El modo autónomo no cambia:** las misiones usan las mismas velocidades y el mismo esquive de siempre. Mientras se maneja con el mando no se puede lanzar una misión, y viceversa.

1. Emparejar el control por Bluetooth con el equipo que tiene el panel abierto (PC o portátil): mantener **SHARE + PS** hasta que la luz parpadee y elegir «Wireless Controller» en Bluetooth de Windows.
2. Abrir el panel en Chrome o Edge y pulsar cualquier botón: la tarjeta dice «PS4 conectado».
3. **OPTIONS** (o el botón «Activar manual») toma el carro.

| Botón | Qué hace |
|---|---|
| **R2** | Adelante. La velocidad depende de cuánto se presione |
| **L2** | Reversa, también proporcional |
| **Joystick derecho ↔** y **cruceta ← →** | Girar. Sin gatillo, gira en el sitio |
| **Cruceta ↑ ↓** | Avance / reversa suave |
| **L1 / R1** | Girar en el sitio a la izquierda / derecha |
| **○** | PARAR y soltar el mando |
| **□** | Cambiar velocidad máxima: lenta 80, media 110, rápida 140 |
| **✕** | Detectar sin moverse |
| **△** | Soltar el mando y lanzar la misión escrita |
| **SHARE** | Zoom del radar |

El control vibra cuando el LiDAR siente algo muy cerca. Aun manejando a mano, el S3 quita el avance si hay un obstáculo al frente (deja girar y retroceder).

El carro para solo si: se suelta el mando, se desconecta el control, se cambia de pestaña, la página deja de mandar órdenes 0,6 s, el S3 no recibe orden en 0,4 s, vence el permiso del orquestador (1,5 s) o se apaga cualquier microservicio. Como por internet una orden puede tardar más de 0,4 s, el `robot` del Victus repite la última cada 150 ms, pero solo mientras sigan llegando órdenes nuevas (0,7 s) y el permiso esté vigente.

Con el mando la cámara en vivo se apaga: no hay fotos ni modelo en ese enlace. La página entrega la velocidad al momento y el orquestador le manda al carro solo la última, sin hacer fila con las anteriores.

Necesita el firmware **1.7** en el S3 (ver abajo). Con 1.6, el panel dice «flashear 1.7» y el carro no se mueve con el mando.

## Encenderlo

1. En el plano, desde `servicios`: `python3 simulacion/banco.py`. Tiene que terminar con `fallos: 0`. Si ahí no llega, no se pasa al piso.
2. Cargar en el S3 `navegacion_autonoma/s3_integral/s3_integral.ino`. En `http://192.168.4.1/` la página tiene que decir versión 1.7, con el frente y el radio de 150 mm confirmados.
3. En el Victus, desde `servicios`: `docker compose --profile modelos up -d --build`.
4. Abrir `http://localhost:4000/`, entrar y esperar a que los servicios digan LISTO.
5. Escribir la frase, por ejemplo «ve a la botella», y pulsar IR. PARAR queda siempre a la vista.
6. En el servidor, `docker compose -f compose.nube.yaml up -d --build`. Sin esa dirección en `LLM_URL` el carro no arranca.

El plano no graba un video del piso: la cámara de ahí es geométrica. El video de la solución se toma en el carro, después de estos pasos.

## Antes de arrancar los contenedores

1. En el S3, cargar otra vez `navegacion_autonoma/s3_integral/s3_integral.ino` (Arduino IDE: placa ESP32S3 Dev Module, PSRAM OPI, Flash 16 MB, partición «16M Flash (3MB APP/9.9MB FATFS)»). El DevKit, que ya acepta PWM entre −140 y 140, no cambia. La cámara queda en 800×600. La página del carro debe decir **Versión 1.7** y que acepta misiones del orquestador y el mando. Antes de cada foto el orquestador detiene el carro, mira y recién ahí lo mueve. Si ve el objeto pedido al frente, lo confirma y avanza hasta quedar cerca. Una silla u otro objeto cercano no cuenta como llegada. Mientras no lo confirme, explora con el esquive del LiDAR y no va derecho contra lo que tenga delante.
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

Abrir `http://localhost:4000/` y entrar con un usuario de `USUARIOS`. La página solo habla con `/graphql`; los scripts pueden seguir usando `Authorization: Bearer <TOKEN>`. También se puede abrir `http://localhost:4000/graphql` y lanzar la consulta `iniciar`. Los servicios tienen que decir LISTO. Recién ahí se escribe la frase y se pulsa IR.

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
python3 pruebas/test_simulacion.py  # el carro del plano llega a la botella con el VLA real
python3 simulacion/mision.py        # imprime el recorrido, al frente y a la izquierda
python3 simulacion/banco.py         # cada orden contra los topes del firmware
python3 pruebas/test_puente_mando.py
python3 pruebas/test_apagar.py      # levanta todos los servicios y apaga cada uno en plena marcha
(cd gateway && npm test)            # GraphQL e inicio de sesión
```

`simulacion/mision.py` es el carro virtual. Usa el mismo VLA y las mismas reglas del orquestador, con un LiDAR de rayos y una cámara geométrica: si la botella entra en los 60 grados, la foto la marca. El giro incluye la inercia medida. No llama al modelo de AWS y no mueve motores. Si ahí no llega, no se pasa al piso. El modelo y la luz del salón siguen probándose en el carro.

`test_apagar.py` arranca los mismos `app.py` e `index.js` de los contenedores, con un carro y un modelo simulados. Necesita `npm ci` en `gateway/` para incluir el gateway. Comprueba que, con todo encendido, el carro sigue buscando, y que al apagar cada uno de los nueve servicios no vuelve a recibir órdenes de movimiento. Lo repite con la pila de la nube (robot detrás del puente y del agente, también apagando esos dos) y con el mando PS4: soltar el mando o apagar orquestador, monitor, puente, agente o robot deja el carro quieto.

El carro, con los motores sin alimentación, se comprueba en `navegacion_autonoma` con `python3 pruebas/verificar.py`. Después hace falta la prueba en el piso, con PARAR a mano: una frase hacia una gaseosa, la secuencia cocina-baño-garaje y apagar cada servicio.
