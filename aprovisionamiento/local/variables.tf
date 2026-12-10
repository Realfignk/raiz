variable "ssh_public_key" {
  type        = string
  description = "Contenido de la llave pública SSH del equipo"
}

variable "win_admin_password" {
  type        = string
  sensitive   = true
  description = "Contraseña del Administrador de Windows Server 2025"
}

variable "win2025_iso_path" {
  type        = string
  default     = "/home/realf/libvirt-images/SERVER_EVAL_x64FRE_en-us.iso"
  description = "Ruta local a la ISO de Windows Server 2025"
}

variable "virtio_iso_path" {
  type        = string
  default     = "/home/realf/libvirt-images/virtio-win.iso"
  description = "Ruta local a la ISO de drivers VirtIO"
}

locals {
  linux_nodes = {
    "hq-xal-srv01"  = { ip = "10.10.1.10",  ram = 2048, vcpu = 2 }
    "ben-coa-srv01" = { ip = "10.10.17.10", ram = 1536, vcpu = 1 }
    "ben-hua-srv01" = { ip = "10.10.33.10", ram = 1024, vcpu = 1 }
  }
}
