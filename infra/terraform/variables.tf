variable "proxmox_endpoint" {
  description = "Proxmox API endpoint URL (e.g., https://proxmox.example.com:8006)"
  type        = string
}

variable "proxmox_api_token" {
  description = "Proxmox API token (format: user@realm!tokenname=secret)"
  type        = string
  sensitive   = true
}

variable "proxmox_node" {
  description = "Proxmox node name where the VM will be created"
  type        = string
}

variable "vm_id" {
  description = "Proxmox VM ID"
  type        = number
  default     = 0  # 0 = auto-assign
}

variable "vm_datastore_id" {
  description = "Datastore for VM disks"
  type        = string
  default     = "local"
}

variable "network_bridge" {
  description = "Proxmox network bridge name"
  type        = string
  default     = "vmbr0"
}

variable "vm_ip_cidr" {
  description = "Static IP for the VM in CIDR notation (e.g., 192.168.1.100/24)"
  type        = string
}

variable "vm_gateway" {
  description = "Default gateway for the VM"
  type        = string
}

variable "dns_servers" {
  description = "DNS server list"
  type        = list(string)
  default     = ["1.1.1.1", "8.8.8.8"]
}

variable "vm_cores" {
  description = "Number of CPU cores for the VM"
  type        = number
  default     = 2
}

variable "vm_memory" {
  description = "Dedicated RAM in MB"
  type        = number
  default     = 4096
}

variable "vm_disk_size" {
  description = "Disk size in GB"
  type        = number
  default     = 40
}

variable "vm_mac" {
  description = "Virtual MAC address for OVH IP Failover (assigned via OVH panel)"
  type        = string
  default     = ""
}

variable "ssh_public_key" {
  description = "SSH public key to inject into the VM for the debian user"
  type        = string
}

variable "vm_password" {
  description = "Password for the debian user (for console access)"
  type        = string
  sensitive   = true
}

variable "network_config_file_id" {
  description = "Proxmox volume ID of the cloud-init network config snippet (e.g., local:snippets/mailrag-network-config.yaml)"
  type        = string
}

variable "cloud_image_url" {
  description = "URL of the Debian cloud image (qcow2) to download"
  type        = string
  default     = "https://cloud.debian.org/images/cloud/bookworm/latest/debian-12-generic-amd64.qcow2"
}
