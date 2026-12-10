resource "libvirt_network" "raiz_net" {
  name      = "raiz-int-net"
  mode      = "nat"
  domain    = "int.litoralcafe.mx"
  addresses = ["10.10.0.0/16"]
  autostart = true

  dns {
    enabled    = true
    local_only = false
  }
}

resource "libvirt_volume" "debian13_base" {
  name   = "debian-13-genericcloud-amd64.qcow2"
  pool   = var.libvirt_pool
  source = "https://cloud.debian.org/images/cloud/trixie/latest/debian-13-genericcloud-amd64.qcow2"
  format = "qcow2"
}

resource "libvirt_volume" "linux_root" {
  for_each       = local.linux_nodes
  name           = "${each.key}-root.qcow2"
  pool           = var.libvirt_pool
  base_volume_id = libvirt_volume.debian13_base.id
  size           = 16106127360 # 15 GiB
}

resource "libvirt_volume" "coa_raid_disks" {
  count  = 2
  name   = "ben-coa-raid-${count.index + 1}.qcow2"
  pool   = var.libvirt_pool
  size   = 5368709120 # 5 GiB c/u
  format = "qcow2"
}

resource "libvirt_cloudinit_disk" "linux_init" {
  for_each = local.linux_nodes
  name     = "${each.key}-init.iso"
  pool     = var.libvirt_pool

  user_data = templatefile("${path.module}/templates/debian_user_data.yml.tftpl", {
    hostname       = each.key
    ssh_public_key = var.ssh_public_key
  })

  network_config = templatefile("${path.module}/templates/debian_net.yml.tftpl", {
    ip_address = each.value.ip
  })
}

resource "libvirt_domain" "linux_vm" {
  for_each   = local.linux_nodes
  name       = each.key
  memory     = each.value.ram
  vcpu       = each.value.vcpu
  autostart  = true
  qemu_agent = true

  cpu {
    mode = "host-passthrough"
  }

  cloudinit = libvirt_cloudinit_disk.linux_init[each.key].id

  network_interface {
    network_id = libvirt_network.raiz_net.id
    hostname   = each.key
  }

  disk {
    volume_id = libvirt_volume.linux_root[each.key].id
  }

  dynamic "disk" {
    for_each = each.key == "ben-coa-srv01" ? libvirt_volume.coa_raid_disks : []
    content {
      volume_id = disk.value.id
    }
  }

  console {
    type        = "pty"
    target_port = "0"
    target_type = "serial"
  }
}

# --- NODO WINDOWS SERVER 2025 (Sede Córdoba: ben-cor-dc01) ---

resource "libvirt_volume" "win_root" {
  name   = "ben-cor-dc01-root.qcow2"
  pool   = var.libvirt_pool
  size   = 32212254720 # 30 GiB
  format = "qcow2"
}

resource "null_resource" "win_autounattend_iso" {
  triggers = {
    password_hash = sha256(var.win_admin_password)
    iso_path      = local.win_unattend_iso
    template_hash = filesha256("${path.module}/templates/autounattend.xml.tftpl")
  }

  provisioner "local-exec" {
    interpreter = ["/bin/bash", "-c"]

    environment = {
      ISO_DESTINO = local.win_unattend_iso
      RESPUESTA_B64 = base64encode(templatefile("${path.module}/templates/autounattend.xml.tftpl", {
        win_admin_password = replace(replace(var.win_admin_password, "&", "&amp;"), "<", "&lt;")
      }))
    }

    command = <<-EOT
      set -euo pipefail
      umask 077

      trabajo=$(mktemp -d)
      temporal=""
      trap 'rm -rf "$trabajo"; rm -f -- "$temporal"' EXIT
      mkdir "$trabajo/contenido"

      xml="$trabajo/contenido/Autounattend.xml"
      iso="$trabajo/respuesta.iso"

      printf '%s' "$RESPUESTA_B64" | base64 --decode > "$xml"
      python3 -c 'import sys, xml.etree.ElementTree as ET; ET.parse(sys.argv[1])' "$xml"

      genisoimage -quiet -J -R -o "$iso" "$trabajo/contenido"
      isoinfo -J -i "$iso" -x /Autounattend.xml > "$trabajo/leido.xml"
      cmp "$xml" "$trabajo/leido.xml"

      temporal=$(mktemp "$ISO_DESTINO.XXXXXX")
      cat "$iso" > "$temporal"
      cmp "$iso" "$temporal"
      mv -T -- "$temporal" "$ISO_DESTINO"
    EOT
  }
}

resource "libvirt_domain" "ben_cor_dc01" {
  depends_on = [null_resource.win_autounattend_iso]
  name       = "ben-cor-dc01"
  memory     = 3584
  vcpu       = 2
  autostart  = true
  machine    = "q35"

  cpu {
    mode = "host-passthrough"
  }

  boot_device {
    dev = ["hd", "cdrom"]
  }

  network_interface {
    network_id = libvirt_network.raiz_net.id
    hostname   = "ben-cor-dc01"
  }

  disk {
    volume_id = libvirt_volume.win_root.id
  }

  disk {
    file = abspath(var.win2025_iso_path)
  }

  disk {
    file = abspath(var.virtio_iso_path)
  }

  disk {
    file = local.win_unattend_iso
  }

  graphics {
    type        = "spice"
    listen_type = "address"
    autoport    = true
  }

  xml {
    xslt = <<-EOF
      <?xml version="1.0" ?>
      <xsl:stylesheet version="1.0" xmlns:xsl="http://www.w3.org/1999/XSL/Transform">
        <xsl:output omit-xml-declaration="yes" indent="yes"/>
        <xsl:template match="node()|@*">
          <xsl:copy>
            <xsl:apply-templates select="node()|@*"/>
          </xsl:copy>
        </xsl:template>
      %{if var.win_cpu_model != null}
        <xsl:template match="/domain/cpu">
          <cpu mode="custom" match="exact">
            <model fallback="allow">${var.win_cpu_model}</model>
          </cpu>
        </xsl:template>
      %{endif}
        <xsl:template match="/domain/on_crash">
          <on_crash>preserve</on_crash>
        </xsl:template>
        <xsl:template match="/domain/devices/disk[@device='cdrom']/target">
          <target dev="sd{substring(@dev, 3, 1)}" bus="sata"/>
        </xsl:template>
        <xsl:template match="/domain/features">
          <features>
            <xsl:apply-templates select="node()|@*"/>
            <hyperv mode="custom">
              <relaxed state="on"/>
              <vapic state="on"/>
              <spinlocks state="on" retries="8191"/>
              <vpindex state="on"/>
              <synic state="on"/>
              <stimer state="on"/>
              <reset state="on"/>
            </hyperv>
          </features>
        </xsl:template>
        <xsl:template match="/domain">
          <domain>
            <xsl:apply-templates select="@*|node()[not(self::clock)]"/>
            <clock offset="localtime">
              <timer name="rtc" tickpolicy="catchup"/>
              <timer name="pit" tickpolicy="delay"/>
              <timer name="hpet" present="no"/>
              <timer name="hypervclock" present="yes"/>
            </clock>
          </domain>
        </xsl:template>
      </xsl:stylesheet>
    EOF
  }
}
