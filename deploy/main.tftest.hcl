mock_provider "aws" {}

run "private_origin" {
  command = plan
  variables {
    admin_ipv4      = "192.0.2.1"
    public_key_path = "main.tftest.hcl"
  }
  assert {
    condition = alltrue([
      for rule in aws_lightsail_instance_public_ports.admin.port_info :
      rule.from_port == 22 && rule.to_port == 22 && rule.protocol == "tcp" &&
      tolist(rule.cidrs) == tolist(["192.0.2.1/32"])
    ])
    error_message = "Only the administrator should have direct SSH access."
  }
}
