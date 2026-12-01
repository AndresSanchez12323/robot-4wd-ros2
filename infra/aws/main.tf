terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}
provider "aws" {
  profile             = "bot-trending"
  region              = "us-east-1"
  allowed_account_ids = ["473309510385"]
  default_tags {
    tags = { Project = "robot-4wd-ros2", ManagedBy = "Terraform" }
  }
}
variable "provision_gpu" {
  type        = bool
  default     = false
  description = "Habilitar después de la aprobación de cuota y configuración del token."
}
variable "tipos_gpu" {
  type        = list(string)
  default     = ["g6.xlarge", "g5.xlarge", "g6e.xlarge"]
  description = "Tipos permitidos, en orden de preferencia. Todos con 24 GB o mas de VRAM (el modelo ocupa unos 19 GB; g4dn no alcanza)."
}
variable "usuarios_panel" {
  type        = string
  sensitive   = true
  default     = ""
  description = "Usuarios del panel: salida de node servicios/gateway/crear-usuario.js <nombre>, separados por coma. Va en un *.auto.tfvars (no se sube)."
  validation {
    condition     = can(regex("^([a-z0-9._-]{2,32}:[0-9a-f]{32}:[0-9a-f]{64})?(,[a-z0-9._-]{2,32}:[0-9a-f]{32}:[0-9a-f]{64})*$", var.usuarios_panel))
    error_message = "Formato: nombre:sal:hash[,nombre:sal:hash]"
  }
}
locals {
  name = "easo-robot-modelos"
  repo = "AndresSanchez12323/robot-4wd-ros2"
  # gh api repos/AndresSanchez12323/robot-4wd-ros2/actions/oidc/customization/sub
  repo_inmutable = "AndresSanchez12323@162742440/robot-4wd-ros2@1470829647"
  instance       = "arn:aws:ec2:us-east-1:473309510385:instance/*"
}
data "aws_vpc" "default" {
  default = true
}
# Todas las zonas: si una se queda sin GPU, el grupo de Auto Scaling prueba en otra.
data "aws_subnets" "gpu" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
  filter {
    name   = "default-for-az"
    values = ["true"]
  }
}
data "aws_ssm_parameter" "ami" {
  name = "/aws/service/deeplearning/ami/x86_64/base-oss-nvidia-driver-gpu-ubuntu-22.04/latest/ami-id"
}
resource "aws_security_group" "gpu" {
  name        = local.name
  description = "Solo salida web para SSM y descarga de modelos"
  vpc_id      = data.aws_vpc.default.id
  # Panel en linea: Caddy atiende HTTPS (443) y el reto de Let's Encrypt / redireccion (80).
  ingress {
    description = "HTTPS del panel"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  ingress {
    description = "HTTP para certificado y redireccion"
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  egress {
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
  egress {
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}
resource "aws_iam_role" "ec2" {
  name = "${local.name}-ec2"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow", Principal = { Service = "ec2.amazonaws.com" }, Action = "sts:AssumeRole"
    }]
  })
}
resource "aws_iam_role_policy" "ssm" {
  name = "ssm-agent"
  role = aws_iam_role.ec2.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow"
      Action = [
        "ssm:DescribeAssociation", "ssm:GetDocument", "ssm:DescribeDocument",
        "ssm:ListAssociations", "ssm:ListInstanceAssociations",
        "ssm:UpdateAssociationStatus", "ssm:UpdateInstanceAssociationStatus",
        "ssm:UpdateInstanceInformation",
        "ssmmessages:CreateControlChannel", "ssmmessages:CreateDataChannel",
        "ssmmessages:OpenControlChannel", "ssmmessages:OpenDataChannel",
        "ec2messages:AcknowledgeMessage", "ec2messages:DeleteMessage",
        "ec2messages:FailMessage", "ec2messages:GetEndpoint",
        "ec2messages:GetMessages", "ec2messages:SendReply"
      ]
      Resource = "*"
    }]
  })
}
resource "aws_iam_role_policy" "token" {
  name = "token"
  role = aws_iam_role.ec2.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect = "Allow", Action = "ssm:GetParameter"
      Resource = [
        "arn:aws:ssm:us-east-1:473309510385:parameter/${local.name}/token",
        "arn:aws:ssm:us-east-1:473309510385:parameter/${local.name}/usuarios",
      ]
    }]
  })
}
# Solo hashes scrypt, nunca claves. desplegar.sh lo lee y lo pasa al gateway como USUARIOS.
resource "aws_ssm_parameter" "usuarios" {
  count = var.usuarios_panel == "" ? 0 : 1
  name  = "/${local.name}/usuarios"
  type  = "SecureString"
  value = var.usuarios_panel
}
# Cada maquina nueva del grupo toma la IP fija al arrancar (arranque.sh).
resource "aws_iam_role_policy" "ip_fija" {
  count = var.provision_gpu ? 1 : 0
  name  = "ip-fija"
  role  = aws_iam_role.ec2.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect = "Allow", Action = "ec2:AssociateAddress"
        Resource = [
          "arn:aws:ec2:us-east-1:473309510385:elastic-ip/${aws_eip.gpu[0].allocation_id}",
          local.instance,
          "arn:aws:ec2:us-east-1:473309510385:network-interface/*",
        ]
      },
      { Effect = "Allow", Action = "ec2:DescribeAddresses", Resource = "*" }
    ]
  })
}
resource "aws_iam_instance_profile" "gpu" {
  name = local.name
  role = aws_iam_role.ec2.name
}
# Una sola maquina con GPU, pero el grupo elige zona y tipo donde AWS tenga capacidad.
# Apagar: aws autoscaling set-desired-capacity --auto-scaling-group-name easo-robot-modelos --desired-capacity 0
# Encender: lo mismo con 1. Al apagar se borra el disco (no cobra); al encender se despliega solo.
resource "aws_launch_template" "gpu" {
  name                   = local.name
  image_id               = data.aws_ssm_parameter.ami.value
  vpc_security_group_ids = [aws_security_group.gpu.id]
  update_default_version = true
  iam_instance_profile {
    name = aws_iam_instance_profile.gpu.name
  }
  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }
  block_device_mappings {
    device_name = "/dev/sda1"
    ebs {
      volume_type           = "gp3"
      volume_size           = 150
      encrypted             = true
      delete_on_termination = true
    }
  }
  tag_specifications {
    resource_type = "instance"
    tags          = { Name = local.name }
  }
  tag_specifications {
    resource_type = "volume"
    tags          = { Name = local.name }
  }
  user_data = base64encode(join("\n", [
    file("${path.module}/bootstrap.sh"),
    "EIP_ID='${one(aws_eip.gpu[*].allocation_id)}'",
    "cat >/opt/robot/deploy-inicial.sh <<'FIN_DEPLOY'",
    file("${path.module}/deploy.sh"),
    "FIN_DEPLOY",
    file("${path.module}/arranque.sh"),
  ]))
}
resource "aws_autoscaling_group" "gpu" {
  count               = var.provision_gpu ? 1 : 0
  name                = local.name
  min_size            = 0
  max_size            = 1
  desired_capacity    = 1
  vpc_zone_identifier = data.aws_subnets.gpu.ids
  health_check_type   = "EC2"
  mixed_instances_policy {
    instances_distribution {
      on_demand_base_capacity                  = 1
      on_demand_percentage_above_base_capacity = 100
      on_demand_allocation_strategy            = "prioritized"
    }
    launch_template {
      launch_template_specification {
        launch_template_id = aws_launch_template.gpu.id
        version            = aws_launch_template.gpu.latest_version
      }
      dynamic "override" {
        for_each = var.tipos_gpu
        content {
          instance_type = override.value
        }
      }
    }
  }
  tag {
    key                 = "Name"
    value               = local.name
    propagate_at_launch = true
  }
  lifecycle {
    # Encender y apagar se hace con set-desired-capacity; Terraform no lo revierte.
    ignore_changes = [desired_capacity]
  }
  depends_on = [aws_iam_role_policy.ssm, aws_iam_role_policy.token, aws_iam_role_policy.ip_fija]
}
# IP fija: el dominio <ip>.sslip.io del panel y el PUENTE_URL del Victus no cambian.
resource "aws_eip" "gpu" {
  count  = var.provision_gpu ? 1 : 0
  domain = "vpc"
  tags   = { Name = local.name }
}
resource "aws_ssm_document" "deploy" {
  name          = "${local.name}-deploy"
  document_type = "Command"
  content = jsonencode({
    schemaVersion = "2.2"
    parameters = {
      Commit = { type = "String", allowedPattern = "^[0-9a-f]{40}$", interpolationType = "ENV_VAR" }
    }
    mainSteps = [{
      action = "aws:runShellScript", name = "Deploy"
      inputs = {
        timeoutSeconds = "3600"
        runCommand     = [file("${path.module}/deploy.sh")]
      }
    }]
  })
}
resource "aws_ssm_document" "tunnel" {
  name          = "${local.name}-tunnel"
  document_type = "Session"
  content = jsonencode({
    schemaVersion = "1.0", sessionType = "Port"
    properties    = { portNumber = "8080", localPortNumber = "18080", type = "LocalPortForwarding" }
  })
}
resource "aws_iam_openid_connect_provider" "github" {
  url            = "https://token.actions.githubusercontent.com"
  client_id_list = ["sts.amazonaws.com"]
}
resource "aws_iam_role" "github" {
  name = "${local.name}-github"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow", Action = "sts:AssumeRoleWithWebIdentity"
      Principal = { Federated = aws_iam_openid_connect_provider.github.arn }
      Condition = { StringEquals = {
        "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
        # El repositorio usa sujetos inmutables (usuario@id/repo@id); se acepta tambien el formato clasico.
        "token.actions.githubusercontent.com:sub" = [
          "repo:${local.repo}:ref:refs/heads/main",
          "repo:${local.repo_inmutable}:ref:refs/heads/main",
        ]
      } }
    }]
  })
}
data "aws_iam_policy_document" "deploy" {
  statement {
    actions   = ["ssm:SendCommand"]
    resources = [aws_ssm_document.deploy.arn]
  }
  statement {
    actions   = ["ssm:SendCommand"]
    resources = [local.instance]
    condition {
      test     = "StringEquals"
      variable = "ssm:resourceTag/Name"
      values   = [local.name]
    }
  }
  statement {
    actions   = ["ssm:GetCommandInvocation"]
    resources = ["*"]
  }
  # La maquina cambia de ID cada vez que el grupo la crea: se busca por etiqueta.
  statement {
    actions   = ["ec2:DescribeInstances"]
    resources = ["*"]
  }
}
resource "aws_iam_role_policy" "github" {
  name   = "deploy"
  role   = aws_iam_role.github.name
  policy = data.aws_iam_policy_document.deploy.json
}
resource "aws_iam_user" "developer" {
  name = "${local.name}-colaborador"
}
resource "aws_iam_user_policy" "deploy" {
  name   = "deploy"
  user   = aws_iam_user.developer.name
  policy = data.aws_iam_policy_document.deploy.json
}
resource "aws_iam_user_policy" "tunnel" {
  name = "tunnel"
  user = aws_iam_user.developer.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "ssm:StartSession", Resource = aws_ssm_document.tunnel.arn },
      {
        Effect    = "Allow", Action = "ssm:StartSession", Resource = local.instance
        Condition = { StringEquals = { "ssm:resourceTag/Name" = local.name } }
      },
      {
        Effect   = "Allow", Action = ["ssm:ResumeSession", "ssm:TerminateSession", "ssmmessages:OpenDataChannel"]
        Resource = "arn:aws:ssm:us-east-1:473309510385:session/$${aws:username}-*"
      }
    ]
  })
}
output "grupo_gpu" {
  value = one(aws_autoscaling_group.gpu[*].name)
}
output "panel" {
  value = one([for ip in aws_eip.gpu[*].public_ip : "https://${replace(ip, ".", "-")}.sslip.io/"])
}
output "github_role" {
  value = aws_iam_role.github.arn
}
output "developer" {
  value = aws_iam_user.developer.name
}
