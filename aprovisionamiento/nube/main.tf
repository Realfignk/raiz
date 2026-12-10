terraform {
  required_version = ">= 1.6.0"
  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }
}

provider "azurerm" {
  features {
    resource_group {
      prevent_deletion_if_contains_resources = false
    }
  }
}

variable "equipo" {
  type    = string
  default = "e00"
}

variable "responsable_matricula" {
  type = string
}

variable "fecha_expiracion" {
  type    = string
  default = "2026-12-15"
}

variable "ssh_public_key" {
  type = string
}

variable "public_dns_label" {
  type        = string
  nullable    = false
  description = "Etiqueta DNS disponible para la IP pública del entorno en Azure"

  validation {
    condition     = length(trimspace(var.public_dns_label)) > 0
    error_message = "Indica una etiqueta DNS para la IP pública de Azure."
  }
}

variable "ssh_admin_cidrs" {
  type        = set(string)
  description = "IPv4 de salida del controlador Ansible y de los administradores autorizados, cada una con /32."
  nullable    = false

  validation {
    condition = length(var.ssh_admin_cidrs) > 0 && alltrue([
      for cidr in var.ssh_admin_cidrs : try(cidrnetmask(cidr) == "255.255.255.255", false)
    ])
    error_message = "Indica al menos una dirección IPv4 de administración en formato CIDR /32."
  }
}

locals {
  prefix = "raiz-${var.equipo}-nube"
  tags = {
    proyecto    = "raiz"
    equipo      = var.equipo
    sitio       = "NUBE"
    responsable = var.responsable_matricula
    expira      = var.fecha_expiracion
  }
}

resource "random_string" "sa_suffix" {
  length  = 6
  special = false
  upper   = false
}

resource "azurerm_resource_group" "rg" {
  name     = "${local.prefix}-rg"
  location = var.location
  tags     = local.tags
}

resource "azurerm_virtual_network" "vnet" {
  name                = "${local.prefix}-vnet"
  address_space       = ["10.20.0.0/16"]
  location            = azurerm_resource_group.rg.location
  resource_group_name = azurerm_resource_group.rg.name
  tags                = local.tags
}

resource "azurerm_subnet" "app" {
  name                 = "snet-app"
  resource_group_name  = azurerm_resource_group.rg.name
  virtual_network_name = azurerm_virtual_network.vnet.name
  address_prefixes     = ["10.20.1.0/24"]
}

resource "azurerm_network_security_group" "nsg" {
  name                = "${local.prefix}-nsg"
  location            = azurerm_resource_group.rg.location
  resource_group_name = azurerm_resource_group.rg.name
  tags                = local.tags

  dynamic "security_rule" {
    for_each = [
      { name = "HTTPS", prio = 100, port = "443", proto = "Tcp", access = "Allow" },
      { name = "HTTP", prio = 105, port = "80", proto = "Tcp", access = "Allow" },
      { name = "WireGuard", prio = 110, port = "51820", proto = "Udp", access = "Allow" },
      { name = "SSH", prio = 120, port = "22", proto = "Tcp", access = "Allow" },
      { name = "SSH-Deny", prio = 125, port = "22", proto = "Tcp", access = "Deny" }
    ]
    content {
      name                       = security_rule.value.name
      priority                   = security_rule.value.prio
      direction                  = "Inbound"
      access                     = security_rule.value.access
      protocol                   = security_rule.value.proto
      source_port_range          = "*"
      destination_port_range     = security_rule.value.port
      source_address_prefix      = security_rule.value.name == "SSH" ? null : "*"
      source_address_prefixes    = security_rule.value.name == "SSH" ? var.ssh_admin_cidrs : null
      destination_address_prefix = "*"
    }
  }
}

resource "azurerm_public_ip" "pip" {
  name                = "${local.prefix}-app01-pip"
  resource_group_name = azurerm_resource_group.rg.name
  location            = azurerm_resource_group.rg.location
  allocation_method   = "Static"
  sku                 = "Standard"
  domain_name_label   = var.public_dns_label
  tags                = local.tags
}

resource "azurerm_network_interface" "nic" {
  name                = "${local.prefix}-app01-nic"
  location            = azurerm_resource_group.rg.location
  resource_group_name = azurerm_resource_group.rg.name
  tags                = local.tags

  ip_configuration {
    name                          = "internal"
    subnet_id                     = azurerm_subnet.app.id
    private_ip_address_allocation = "Static"
    private_ip_address            = "10.20.1.10"
    public_ip_address_id          = azurerm_public_ip.pip.id
  }
}

resource "azurerm_network_interface_security_group_association" "nsg_assoc" {
  network_interface_id      = azurerm_network_interface.nic.id
  network_security_group_id = azurerm_network_security_group.nsg.id
}

resource "azurerm_linux_virtual_machine" "app01" {
  name                = "${local.prefix}-app01"
  resource_group_name = azurerm_resource_group.rg.name
  location            = azurerm_resource_group.rg.location
  size                = "Standard_B2als_v2"
  admin_username      = "ansible"
  tags                = local.tags

  network_interface_ids = [azurerm_network_interface.nic.id]

  admin_ssh_key {
    username   = "ansible"
    public_key = var.ssh_public_key
  }

  os_disk {
    caching              = "ReadWrite"
    storage_account_type = "StandardSSD_LRS"
  }

  source_image_reference {
    publisher = "Debian"
    offer     = "debian-12"
    sku       = "12-gen2"
    version   = "latest"
  }
}

resource "azurerm_storage_account" "backups" {
  name                     = "st${var.equipo}raiz${random_string.sa_suffix.result}"
  resource_group_name      = azurerm_resource_group.rg.name
  location                 = azurerm_resource_group.rg.location
  account_tier             = "Standard"
  account_replication_type = "LRS"
  tags                     = local.tags
}

resource "azurerm_storage_container" "db_backups" {
  name                  = "respaldos-trazabilidad"
  storage_account_id    = azurerm_storage_account.backups.id
  container_access_type = "private"
}

output "nube_public_ip" {
  value = azurerm_public_ip.pip.ip_address
}

output "nube_public_fqdn" {
  value = azurerm_public_ip.pip.fqdn
}

output "storage_connection_string" {
  value     = azurerm_storage_account.backups.primary_connection_string
  sensitive = true
}

variable "location" {
  type        = string
  description = "Región permitida por la suscripción Azure for Students"
}
