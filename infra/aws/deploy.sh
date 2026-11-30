#!/bin/bash
# Arranque fijo: va dentro del documento SSM (cambiarlo pide terraform apply).
# Solo comprueba que el commit es el ultimo de main y lo saca. La logica del despliegue
# vive en el repo (infra/aws/desplegar.sh), asi que se actualiza sola con cada push a main.
set -euo pipefail
umask 077
cloud-init status --wait
cd /opt/robot
exec 9>deployment.lock
flock -w 900 9
commit="${SSM_Commit:?}"
[[ "$commit" =~ ^[0-9a-f]{40}$ ]]
remote=https://github.com/AndresSanchez12323/robot-4wd-ros2.git
if [[ ! -d repo/.git ]]; then
  git clone --no-checkout "$remote" repo
fi
git -C repo fetch "$remote" +refs/heads/main:refs/remotes/origin/main
git -C repo merge-base --is-ancestor "$commit" refs/remotes/origin/main
# Una ejecución que se quedó en cola no debe desplegar un commit viejo.
if [[ "$commit" != "$(git -C repo rev-parse refs/remotes/origin/main)" ]]; then
  echo "Omitido: ya hay otro commit publicado en main"
  exit 0
fi
previous=$(cat revision 2>/dev/null || true)
git -C repo checkout --detach "$commit"
# Se copia antes de ejecutar: si hay que volver al commit anterior, el script no cambia a mitad.
install -m 0700 repo/infra/aws/desplegar.sh desplegar.run.sh
export COMMIT="$commit" PREVIO="$previous"
exec bash /opt/robot/desplegar.run.sh
