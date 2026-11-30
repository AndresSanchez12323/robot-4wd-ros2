#!/bin/bash
# Despliegue en la EC2. Lo lanza deploy.sh (documento SSM) con el commit ya sacado en repo/.
# Corre como root en /opt/robot con el candado tomado. Cambiar este archivo y hacer push a
# main basta: el siguiente despliegue ya usa la version nueva.
set -euo pipefail
umask 077
cd /opt/robot
commit="${COMMIT:?}"
previous="${PREVIO:-}"

param() {
  aws ssm get-parameter --name "/easo-robot-modelos/$1" --region us-east-1 --with-decryption \
    --query Parameter.Value --output text
}
token=$(param token)
[[ "$token" =~ ^[a-zA-Z0-9._~-]{16,128}$ ]]
# Usuarios del panel (node servicios/gateway/crear-usuario.js). Sin el parametro nadie entra a la pagina.
usuarios=$(param usuarios 2>/dev/null || true)
if [[ -n "$usuarios" && ! "$usuarios" =~ ^[a-z0-9._:,-]+$ ]]; then
  echo "El parametro usuarios tiene un formato invalido" >&2
  exit 1
fi
imds=$(curl -fsS --max-time 3 -X PUT http://169.254.169.254/latest/api/token \
  -H "X-aws-ec2-metadata-token-ttl-seconds: 60")
ip=$(curl -fsS --max-time 3 -H "X-aws-ec2-metadata-token: $imds" \
  http://169.254.169.254/latest/meta-data/public-ipv4)
[[ "$ip" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]]
dominio="${ip//./-}.sslip.io"
printf 'TOKEN=%s\nUSUARIOS=%s\nDOMINIO=%s\n' "$token" "$usuarios" "$dominio" >runtime.env
unset token usuarios

export MODELOS_DIR=/opt/robot/modelos
install -d -m 0750 "$MODELOS_DIR"
model=Qwen3VL-30B-A3B-Instruct-Q4_K_M.gguf
projector=mmproj-Qwen3VL-30B-A3B-Instruct-Q8_0.gguf
base=https://huggingface.co/Qwen/Qwen3-VL-30B-A3B-Instruct-GGUF/resolve/f54435e6cc31258f04b0969105c3f6badb197931
for name in "$model" "$projector"; do
  if [[ ! -s "$MODELOS_DIR/$name" ]]; then
    curl --fail --location --retry 4 --retry-delay 2 "$base/$name" -o "$MODELOS_DIR/$name.partial"
    case "$name" in
      "$model") sha=87bb374d849f80ebdfabb304189fac9e0bd35a0f74506e6a59c51b206cbe863b ;;
      "$projector") sha=82a9966edfdbc1b18a27fd90af96d50cbf111a51484f6290e946dccf461c8150 ;;
    esac
    printf '%s  %s\n' "$sha" "$MODELOS_DIR/$name.partial" | sha256sum -c -
    mv "$MODELOS_DIR/$name.partial" "$MODELOS_DIR/$name"
  fi
done

compose() {
  docker compose --env-file /opt/robot/runtime.env -f /opt/robot/repo/servicios/compose.aws.yaml "$@"
}
sano() {
  local ruta
  for ruta in "$@"; do
    curl -fsS --max-time 4 "http://127.0.0.1:8080/$ruta/salud" >/dev/null || return 1
  done
}
health() {
  for ((attempt=0;attempt<120;attempt++)); do
    if sano "$@"; then
      return 0
    fi
    sleep 3
  done
  return 1
}

if compose up -d --build --remove-orphans && health llm vlm gpu gateway puente; then
  printf '%s\n' "$commit" >revision
else
  compose logs --tail 40 modelo gateway puente caddy || true
  if [[ -n "$previous" && "$previous" != "$commit" ]]; then
    git -C repo checkout --detach "$previous"
    compose up -d --build
    health llm vlm gpu
  fi
  exit 1
fi

# El certificado HTTPS lo pide Caddy al arrancar; puede tardar unos segundos la primera vez.
for ((attempt=0;attempt<20;attempt++)); do
  if curl -fsS --max-time 8 "https://$dominio/salud" >/dev/null; then
    echo "Panel en linea: https://$dominio/"
    exit 0
  fi
  sleep 6
done
echo "Aviso: los servicios estan sanos pero https://$dominio/ aun no responde (certificado)." >&2
compose logs --tail 30 caddy || true
