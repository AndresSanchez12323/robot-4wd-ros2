#!/bin/bash
# Corre en CADA encendido de la maquina (robot-arranque.service), no solo en el primero:
# con el grupo en espera, apagar detiene la maquina y encender la vuelve a arrancar con su disco.
# En cada encendido:
#   1. instala Docker y lo demas si aun no estaba (solo la primera vez),
#   2. toma la IP fija (el panel y el PUENTE_URL del Victus no cambian),
#   3. despliega el ultimo commit de main. Si el modelo ya esta en el disco no se descarga otra vez.
set -uo pipefail
cd /opt/robot
token=$(curl -fsS --max-time 3 -X PUT http://169.254.169.254/latest/api/token \
  -H "X-aws-ec2-metadata-token-ttl-seconds: 300")
imds() {
  curl -fsS --max-time 3 -H "X-aws-ec2-metadata-token: $token" "http://169.254.169.254/latest/meta-data/$1"
}
# Una maquina nueva que el grupo crea solo para dejarla en espera se detiene enseguida:
# no se prepara nada (se haria a medias). Todo se hace cuando de verdad se enciende.
estado=$(imds autoscaling/target-lifecycle-state || echo InService)
if [[ "$estado" == Warmed:* ]]; then
  echo "Maquina para el grupo en espera ($estado): no se despliega"
  exit 0
fi
set -e

if [[ ! -f .instalado ]]; then
  bash /opt/robot/bootstrap.sh
  touch .instalado
fi

EIP_ID=$(cat /opt/robot/eip-id)
yo=$(imds instance-id)
for ((intento=0;intento<10;intento++)); do
  if aws ec2 associate-address --region us-east-1 --allocation-id "$EIP_ID" \
      --instance-id "$yo" --allow-reassociation >/dev/null; then
    break
  fi
  sleep 6
done
# desplegar.sh arma el dominio con la IP publica: se espera a que IMDS ya muestre la IP fija.
fija=$(aws ec2 describe-addresses --region us-east-1 --allocation-ids "$EIP_ID" \
  --query 'Addresses[0].PublicIp' --output text)
for ((intento=0;intento<30;intento++)); do
  ip=$(imds public-ipv4 || true)
  [[ "$ip" == "$fija" ]] && break
  sleep 2
done

commit=$(git ls-remote https://github.com/AndresSanchez12323/robot-4wd-ros2.git refs/heads/main | cut -f1)
[[ "$commit" =~ ^[0-9a-f]{40}$ ]]
SSM_Commit="$commit" exec bash /opt/robot/deploy-inicial.sh
