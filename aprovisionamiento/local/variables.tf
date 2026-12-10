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
  description = "Ruta local a la ISO de Windows Server 2025"
}

variable "virtio_iso_path" {
  type        = string
  description = "Ruta local a la ISO de drivers VirtIO"
}

variable "win_unattend_iso_path" {
  type        = string
  description = "Ruta de salida para la ISO de instalación desatendida, en el hipervisor"
}

variable "win_cpu_model" {
  type        = string
  default     = null
  description = "Modelo de CPU de libvirt para Córdoba. Omite el valor para usar la CPU del host."

  validation {
    condition     = var.win_cpu_model == null || can(regex("^[A-Za-z0-9_.+-]+$", var.win_cpu_model))
    error_message = "Usa un nombre de modelo de CPU de libvirt válido."
  }
}

variable "libvirt_uri" {
  type        = string
  default     = "qemu:///system"
  description = "URI del hipervisor libvirt dedicado a este entorno"
}

variable "libvirt_pool" {
  type        = string
  default     = "default"
  description = "Pool de almacenamiento de libvirt utilizado por este entorno"
}

locals {
  win_unattend_iso = abspath(var.win_unattend_iso_path)
  linux_nodes = {
    "hq-xal-srv01"  = { ip = "10.10.1.10", ram = 2048, vcpu = 2 }
    "ben-coa-srv01" = { ip = "10.10.17.10", ram = 1536, vcpu = 1 }
    "ben-hua-srv01" = { ip = "10.10.33.10", ram = 1024, vcpu = 1 }
  }
}
