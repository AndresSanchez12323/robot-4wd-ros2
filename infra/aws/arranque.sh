# Parte final del arranque (user_data). Terraform la pega despues de bootstrap.sh, con EIP_ID
# definido y deploy.sh copiado en /opt/robot/deploy-inicial.sh.
# El grupo de Auto Scaling puede crear la maquina en cualquier zona y con cualquiera de los tipos
# de GPU permitidos, asi que cada maquina nueva:
#   1. toma la IP fija (el panel y el PUENTE_URL del Victus no cambian),
#   2. despliega sola el ultimo commit de main, sin esperar a GitHub Actions.
imds=$(curl -fsS --max-time 3 -X PUT http://169.254.169.254/latest/api/token \
  -H "X-aws-ec2-metadata-token-ttl-seconds: 120")
yo=$(curl -fsS --max-time 3 -H "X-aws-ec2-metadata-token: $imds" \
  http://169.254.169.254/latest/meta-data/instance-id)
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
  ip=$(curl -fsS --max-time 3 -H "X-aws-ec2-metadata-token: $imds" \
    http://169.254.169.254/latest/meta-data/public-ipv4 || true)
  [[ "$ip" == "$fija" ]] && break
  sleep 2
done

commit=$(git ls-remote https://github.com/AndresSanchez12323/robot-4wd-ros2.git refs/heads/main | cut -f1)
[[ "$commit" =~ ^[0-9a-f]{40}$ ]]
chmod 0700 /opt/robot/deploy-inicial.sh
# Va en su propia unidad: deploy.sh espera a que cloud-init termine, y este script es parte de cloud-init.
systemd-run --unit robot-primer-despliegue --setenv=SSM_Commit="$commit" \
  bash /opt/robot/deploy-inicial.sh
