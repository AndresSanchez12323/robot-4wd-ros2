# Modelos del robot en AWS

Cuenta de trading bot **473309510385**, perfil local **bot-trending**, región **us-east-1**. Terraform valida el ID de cuenta antes de operar. La instancia se llama **easo-robot-modelos**. El archivo de estado local debe conservarse en el equipo administrador.

La EC2 ejecuta los servicios LLM, VLM y GPU. Los dos primeros comparten Qwen3-VL-30B-A3B-Instruct Q4_K_M con su proyector Q8_0. Tiene 4096 tokens de contexto, una sesión simultánea y las capas en la GPU. Gateway, orquestador, monitor, catálogo, bitácora, robot y VLA siguen en el Victus; el ESP32 y el LiDAR, en el carro. El túnel de Systems Manager transporta las solicitudes a los modelos.

## Infraestructura

Desde esta carpeta, el administrador ejecuta:

```powershell
terraform init
terraform plan -out base.tfplan
terraform apply base.tfplan
```

El primer plan crea IAM, los documentos de Systems Manager y el grupo de seguridad. Cuando AWS conceda 4 vCPU On-Demand para G y VT, guarda el mismo token de `servicios/.env` como un **SecureString** con nombre `/easo-robot-modelos/token` en Parameter Store de esta cuenta. Se aceptan entre 16 y 128 caracteres alfanuméricos o `._~-`. El token se mantiene fuera de Git y del estado Terraform.

Crea `trading.auto.tfvars` con `provision_gpu = true` en el equipo administrador y conserva ese ajuste durante la vida de la instancia. Luego ejecuta:

```powershell
terraform plan -out gpu.tfplan
terraform apply gpu.tfplan
gh variable set ROBOT_AWS_ROLE --body "$(terraform output -raw github_role)"
```

Espera que la instancia aparezca en Systems Manager y ejecuta el workflow **Desplegar modelos en AWS** desde `main`. La primera ejecución descarga aproximadamente 19 GB de pesos. La instancia acepta tráfico entrante únicamente a través de Systems Manager. El grupo de seguridad carece de reglas de entrada.

## Colaborador

El usuario IAM **easo-robot-modelos-colaborador** puede invocar el documento de despliegue y abrir el túnel de modelos. Si requiere ejecutar AWS CLI directamente, el administrador configura una credencial para ese usuario y la entrega por un canal privado. Para acceso a código, añade la cuenta GitHub del compañero como colaborador del repositorio.

El compañero edita desde VS Code, hace commit y push a su rama, y se integra el cambio a `main`. Cada push a `main` activa GitHub Actions, que se autentica con un rol IAM mediante OIDC y envía el SHA a Systems Manager. La EC2 comprueba que el SHA esté publicado en `main`. También puede volver a ejecutar el workflow desde la pestaña Actions. Los cambios de infraestructura se aplican con Terraform desde la sesión del administrador.

## Conectar el Victus

Instala AWS CLI y el complemento Session Manager. Con el perfil del colaborador o el perfil administrador, ejecuta en PowerShell reemplazando el ID por el de Terraform:

```powershell
aws ssm start-session --target (aws ec2 describe-instances --filters Name=tag:Name,Values=easo-robot-modelos Name=instance-state-name,Values=running --query "Reservations[0].Instances[0].InstanceId" --output text --profile bot-trending --region us-east-1) --document-name easo-robot-modelos-tunnel --profile bot-trending --region us-east-1
```

Mantén esa ventana abierta. Desde `servicios` verifica los tres endpoints `http://127.0.0.1:18080/llm/salud`, `http://127.0.0.1:18080/vlm/salud` y `http://127.0.0.1:18080/gpu/salud`. Con el token correspondiente en `.env`, arranca la aplicación local:

```powershell
docker compose -f compose.yaml -f compose.victus-aws.yaml up -d --build gateway
```

La misión continúa en http://localhost:4000/. Comprueba que los servicios estén listos antes de enviar órdenes. Para volver al modo local, levanta el Compose habitual con los perfiles `modelos` y `llm-local`.

La máquina con GPU la crea el grupo de Auto Scaling **easo-robot-modelos** (una sola máquina). Si AWS no tiene capacidad, prueba en orden `g6.xlarge`, `g5.xlarge` y `g6e.xlarge` (todas con 24 GB o más de VRAM) en cualquier zona. En cada encendido, la máquina toma la IP elástica y despliega sola el último `main` (`arranque.sh`, que corre como `robot-arranque.service`). El workflow la busca por la etiqueta `Name` porque su ID puede cambiar.

Se cobra mientras está encendida, incluso entre misiones. Encender y apagar:

```powershell
# Encender (3-5 minutos si la máquina estaba en espera; unos 20 si hay que crear una nueva)
aws autoscaling set-desired-capacity --auto-scaling-group-name easo-robot-modelos --desired-capacity 1 --profile bot-trending --region us-east-1
# Apagar (la máquina queda detenida en el grupo en espera: solo cobra su disco y la IP fija)
aws autoscaling set-desired-capacity --auto-scaling-group-name easo-robot-modelos --desired-capacity 0 --profile bot-trending --region us-east-1
```

El grupo tiene un **grupo en espera** (warm pool) con la máquina detenida: al apagar no se borra, conserva el modelo de 18 GB en su disco de 150 GB (unos 12 USD al mes). Al encender arranca esa misma máquina y no descarga nada. Si AWS no tiene capacidad para su tipo en su zona, el grupo crea una máquina nueva con los otros tipos y ese arranque vuelve a tardar unos 20 minutos. Un push con la máquina apagada no falla: el workflow avisa y la máquina despliega ese commit al encender.
