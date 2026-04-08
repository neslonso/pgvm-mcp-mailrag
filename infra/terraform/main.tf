terraform {
  required_version = ">= 1.5"

  required_providers {
    proxmox = {
      source  = "bpg/proxmox"
      version = "~> 0.98"
    }
  }
}

provider "proxmox" {
  endpoint  = var.proxmox_endpoint
  api_token = var.proxmox_api_token
  insecure  = true
}

# Debian 12 cloud image
resource "proxmox_virtual_environment_download_file" "debian12" {
  content_type = "import"
  datastore_id = var.vm_datastore_id
  node_name    = var.proxmox_node
  url          = var.cloud_image_url
  file_name    = "debian-12-generic-amd64.qcow2"
}

resource "proxmox_virtual_environment_vm" "mailrag" {
  name      = "mailrag"
  node_name = var.proxmox_node
  vm_id     = var.vm_id > 0 ? var.vm_id : null
  on_boot   = true

  cpu {
    cores = var.vm_cores
    type  = "x86-64-v2-AES"
  }

  memory {
    dedicated = var.vm_memory
  }

  # Serial device — CRITICAL: prevents Debian 12 kernel panic on disk resize
  serial_device {}

  disk {
    datastore_id = var.vm_datastore_id
    import_from  = proxmox_virtual_environment_download_file.debian12.id
    interface    = "scsi0"
    size         = var.vm_disk_size
  }

  network_device {
    bridge      = var.network_bridge
    mac_address = var.vm_mac != "" ? var.vm_mac : null
  }

  initialization {
    datastore_id         = var.vm_datastore_id
    network_data_file_id = var.network_config_file_id
    user_account {
      username = "debian"
      password = var.vm_password
      keys     = [var.ssh_public_key]
    }
  }

  stop_on_destroy = true
}
