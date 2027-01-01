terraform {
  required_version = ">= 1.7"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

variable "region" {
  default = "us-east-1"
}

variable "admin_ipv4" {
  type = string
  validation {
    condition     = can(cidrnetmask("${var.admin_ipv4}/32"))
    error_message = "Supply a single administrator IPv4 address."
  }
}

variable "public_key_path" {
  type = string
}

provider "aws" {
  region = var.region
}

resource "aws_lightsail_key_pair" "admin" {
  name       = "invoiceflow-admin"
  public_key = trimspace(file(pathexpand(var.public_key_path)))
}

resource "aws_lightsail_instance" "app" {
  name              = "invoiceflow"
  availability_zone = "${var.region}a"
  blueprint_id      = "ubuntu_24_04"
  bundle_id         = "small_3_0"
  ip_address_type   = "ipv4"
  key_pair_name     = aws_lightsail_key_pair.admin.name
  user_data         = file("${path.module}/bootstrap.sh")

  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_lightsail_instance_public_ports" "admin" {
  instance_name = aws_lightsail_instance.app.name
  port_info {
    protocol  = "tcp"
    from_port = 22
    to_port   = 22
    cidrs     = ["${var.admin_ipv4}/32"]
  }
}

output "server_ip" {
  value = aws_lightsail_instance.app.public_ip_address
}
