output "vm_ip" {
  description = "IP address of the provisioned VM (use in Ansible inventory)"
  value       = split("/", var.vm_ip_cidr)[0]
}

output "vm_id" {
  description = "Proxmox VM ID"
  value       = proxmox_virtual_environment_vm.mailrag.vm_id
}
