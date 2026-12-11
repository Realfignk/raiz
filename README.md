# RAÍZ como código

Laboratorio de Grupo Litoral Café con cuatro VM KVM y un portal HTTPS en Azure. OpenTofu administra las VM y los recursos de nube. Ansible configura DNS, OpenLDAP, Keycloak, Zabbix, correo, el NAS de Coatepec y los respaldos. Docker Compose levanta los servicios de Xalapa y el portal con PostgreSQL.

## Antes de clonar

- Usa un hipervisor **Linux amd64 con KVM/libvirt dedicado**. Ejecuta los comandos desde ese hipervisor, con acceso a `qemu:///system` y un pool de libvirt activo y escribible.
- Mantén la red de administración del clon separada de la del laboratorio actual. El inventario usa IP fijas en `10.10.0.0/16` y la red Azure usa `10.20.0.0/16`. No deben solaparse con redes a las que necesites acceder desde el controlador. Conserva libre el nombre `raiz-int-net` en el hipervisor.
- Instala Git, Make, Bash, OpenTofu, Azure CLI, Python 3 con `venv`, cliente OpenSSH, OpenSSL, WireGuard y `genisoimage` con `isoinfo`.
- Usa credenciales de Azure con permiso para crear y eliminar un grupo de recursos dedicado. Comprueba que haya cuota para dos vCPU y que el SKU `Standard_B2als_v2` esté disponible en la región. Escoge un `equipo` y una etiqueta DNS distintos de los del laboratorio actual e identifica la IPv4 pública de salida del controlador Ansible para autorizar SSH.
- Para clonar desde un repositorio privado, acepta la invitación del propietario y autentícate con tu propia cuenta de GitHub. [Invitar colaboradores](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/repository-access-and-collaboration/inviting-collaborators-to-a-personal-repository)

### Recursos para un primer despliegue

| Entorno | RAM | CPU | Disco |
| --- | ---: | --- | --- |
| Cuatro VM locales, según el código | 8 GiB | 6 vCPU asignadas | 85 GiB de capacidad virtual, incluidos 10 GiB para los dos discos del RAID |
| Hipervisor dedicado para una prueba de levantamiento | 12 GiB | 4 núcleos x86-64 con Intel VT-x o AMD-V | 100 GiB libres para los discos y los medios de instalación |
| Azure, aprovisionado por separado | 4 GiB | 2 vCPU | SSD administrado de SO de 30 GiB en el despliegue de referencia, más Azure Blob |

La fila del hipervisor es una estimación para una prueba corta sin carga adicional ni un segundo laboratorio simultáneo. Las 6 vCPU de las VM pueden compartir los núcleos del anfitrión. Los 8 GiB asignados a las VM no incluyen la memoria que necesita Linux. [Tamaño de VM de Azure](https://learn.microsoft.com/azure/virtual-machines/sizes/general-purpose/basv2-series)

### Imágenes y rutas

Solo hay que obtener manualmente las dos ISO de Córdoba. Guárdalas **en el hipervisor, fuera del clon**, bajo un directorio accesible para libvirt, por ejemplo `/var/lib/libvirt/images/raiz-iso/`. Los nombres de archivo son ejemplos. Si conservas otro nombre o ubicación, pon la ruta absoluta real en `aprovisionamiento/local/terraform.tfvars`.

| Imagen | Cómo se obtiene | Ruta de ejemplo en el hipervisor |
| --- | --- | --- |
| Debian 13 amd64 GenericCloud | OpenTofu descarga la [imagen QCOW2 oficial](https://cloud.debian.org/images/cloud/trixie/latest/debian-13-genericcloud-amd64.qcow2) en el pool de libvirt. | Automática |
| Windows Server 2025 | Descarga la [ISO de evaluación amd64 en inglés (Estados Unidos)](https://www.microsoft.com/en-us/evalcenter/download-windows-server-2025). La instalación desatendida selecciona el índice 2, que debe corresponder a Desktop Experience. | `/var/lib/libvirt/images/raiz-iso/Windows-Server-2025.iso` |
| Controladores VirtIO | Descarga la [ISO estable de VirtIO](https://github.com/virtio-win/virtio-win-pkg-scripts#readme) con `viostor` y `NetKVM` para `2k25/amd64`. | `/var/lib/libvirt/images/raiz-iso/virtio-win.iso` |
| Respuesta de instalación de Córdoba | OpenTofu la genera con las credenciales de este clon. Usa una ruta libre en un directorio escribible por el usuario que ejecuta OpenTofu. | `/var/lib/libvirt/images/raiz-iso/ben-cor-dc01-unattend.iso` |

```hcl
win2025_iso_path      = "/var/lib/libvirt/images/raiz-iso/Windows-Server-2025.iso"
virtio_iso_path       = "/var/lib/libvirt/images/raiz-iso/virtio-win.iso"
win_unattend_iso_path = "/var/lib/libvirt/images/raiz-iso/ben-cor-dc01-unattend.iso"
```

La VM de Azure usa Debian 12 del catálogo de Azure. Compose descarga las imágenes de contenedor y construye el portal desde el código. Estos archivos no se suben a GitHub.

## Configuración del clon

En Bash, sustituye la URL por la del repositorio del equipo.

```bash
git clone URL_DEL_REPOSITORIO raiz
cd raiz
python3 -m venv .venv
source .venv/bin/activate
python -m pip install "ansible-core==2.19.11" "pywinrm==0.5.0"
python3 configuracion/preparar_entorno.py
umask 077
cp .env.example .env
for modulo in local nube; do
  cp "aprovisionamiento/$modulo/terraform.tfvars.example" \
     "aprovisionamiento/$modulo/terraform.tfvars"
done
cat .raiz/id_ed25519.pub
```

El generador crea una identidad SSH, las claves WireGuard, las contraseñas y los hashes de correo y LDAP de este entorno. Cifra los valores de Ansible en `configuracion/group_vars/all/vault.yml`. La contraseña del Vault queda en `.vault_pass` y los datos de las cuentas de prueba en `.raiz/cuentas-prueba.json`. Todos esos archivos están excluidos de Git. El generador rechaza una segunda ejecución si ya existen credenciales.

Completa los archivos privados que acabas de copiar.

| Archivo | Valores |
| --- | --- |
| `.env` | `ARM_CLIENT_ID`, `ARM_CLIENT_SECRET`, `ARM_TENANT_ID` y `ARM_SUBSCRIPTION_ID` del entorno de Azure. Conserva `ANSIBLE_PRIVATE_KEY_FILE=.raiz/id_ed25519`. |
| `aprovisionamiento/local/terraform.tfvars` | Pega el contenido de la clave **pública** en `ssh_public_key`. Indica las rutas absolutas de las ISO Windows y VirtIO y una ruta nueva para `win_unattend_iso_path`, en un directorio escribible por el controlador y accesible para libvirt. Indica el URI y el pool del hipervisor aislado. Por defecto Windows usa la CPU del host. Si requiere un modelo específico, consulta `virsh domcapabilities` y usa `win_cpu_model`. |
| `aprovisionamiento/nube/terraform.tfvars` | Usa la misma clave pública. Elige `equipo` con letras minúsculas y números, `responsable_matricula`, `fecha_expiracion`, `location`, una `public_dns_label` propia y las IPv4 autorizadas en `ssh_admin_cidrs`, cada una con `/32`. |

El estado de OpenTofu se guarda en cada módulo local y contiene datos sensibles. Conserva una copia privada si necesitas poder destruir los recursos más adelante. La ISO de instalación desatendida contiene la contraseña inicial de Windows. Mantenla en el hipervisor dedicado y retírala cuando hayas desmontado el clon.

Antes de compartir, revisa `git status --short` y, si tienes Gitleaks, ejecuta `gitleaks git --redact` para escanear el historial. Las ISO, los discos, el estado, el Vault real y las credenciales generadas quedan fuera del repositorio.

## Levantar y comprobar

`TF_VAR_win_admin_password` entrega a OpenTofu la misma contraseña que Ansible obtiene de Vault para WinRM. La asignación siguiente pasa el valor al proceso sin mostrarlo.

```bash
set -o pipefail
TF_VAR_win_admin_password="$(
  ansible-vault view --vault-password-file .vault_pass configuracion/group_vars/all/vault.yml |
    python3 -c 'import json, sys; print(json.load(sys.stdin)["vault_win_admin_password"])'
)" && export TF_VAR_win_admin_password && make up
```

La primera ejecución descarga las imágenes y espera el arranque de Linux y WinRM en Córdoba. Windows dispone de hasta 30 minutos para terminar la instalación y aceptar la conexión. Si el aprovisionamiento acabó y solo falló la configuración, corrige el fallo en el entorno aislado y usa `make config`. Si se interrumpió antes, repite `make up` desde el mismo clon para conservar su estado.

Para comprobar la reconstrucción, ejecuta `make up` otra vez con el mismo estado y la misma contraseña de Windows. Revisa que OpenTofu no proponga cambios y que la recapitulación de Ansible no registre fallos ni cambios no justificados. El SAS se reutiliza hasta que le queden menos de 24 horas. Durante un laboratorio prolongado, `make respaldos-config` fuerza la renovación del permiso de subida a Azure Blob.

```bash
virsh --readonly --connect qemu:///system list --all
fqdn="$(tofu -chdir=aprovisionamiento/nube output -raw nube_public_fqdn)"
curl --fail --show-error "https://$fqdn/"
curl --silent --show-error --output /dev/null --write-out '%{http_code}\n' "https://$fqdn/api/lotes"
```

La consulta anónima de lotes debe devolver HTTP 401. Abre `https://$fqdn/login` y `https://$fqdn/monitoreo/` con `prueba.sso` y su clave de prueba local. Confirma que la segunda pantalla usa la misma sesión y que Zabbix tiene latidos de los cinco nodos. Desde el laboratorio, comprueba además el montaje `/srv/nas` y el RAID de Coatepec, el acceso de lectura a `evidencias` y el envío entre los buzones de prueba. El servicio `raiz-respaldos.timer` ejecuta las copias a las 00, 06, 12 y 18 UTC. Comprueba al menos una publicación en el NAS y en Azure Blob antes de dar por cerrado el ensayo.

Para probar rendimiento, instala `pruebas/requirements.txt` en el entorno virtual. Verifica primero las claves de host SSH de Xalapa y Azure y carga `.raiz/id_ed25519` en tu agente SSH. Ejecuta `make test` desde el clon. La prueba crea y elimina lotes sintéticos y guarda los resultados en `docs/rendimiento/`.

## Desmontar el clon

Confirma que estás en el clon de prueba y que sus estados locales apuntan al hipervisor y grupo Azure dedicados. Ejecuta `make down` con la misma configuración de Windows y Azure que usaste para levantarlo. Este comando destruye recursos y datos **del entorno al que apunta ese estado**. Verifica que desaparecieron las cuatro VM y el grupo de recursos del clon. Conserva la evidencia que necesites y retira la ISO de instalación desatendida y las credenciales locales al terminar.

## Qué se ha validado

- En el laboratorio existente se verificaron el portal, SSO y MFA, monitoreo con alertas, correo, el NAS y los respaldos con restauración.
- Coatepec se reconstruyó por separado en una VM Debian 13 desechable. Se verificaron Samba, la segunda ejecución sin cambios y el montaje por UUID tras reiniciar.
- En un clon nuevo del commit `42e6c18`, `make up` creó 16 recursos locales y 11 en Azure. Ansible terminó sin fallos en los cinco nodos y Zabbix recibió métricas de todos.

### Tiempos medidos en el hipervisor de prueba

Pruebas del 10 de diciembre de 2026. Los tiempos dependen del equipo, la red y las descargas.

| Operación | Tiempo | Resultado |
| --- | ---: | --- |
| Primer `make up` desde el clon nuevo | 38 min 02.86 s | Cuatro VM locales y Azure. Cinco nodos con métricas en Zabbix. |
| Segundo `make up` del ensayo anterior | 3 min 02.62 s | Ansible terminó sin cambios ni fallos. |
| `make down` del ensayo anterior | 1 min 58.53 s | Se eliminaron 16 recursos locales y 11 de Azure. |
| Falla reversible de IMAP en Coatepec | 8.60 s | Desde la orden de parada de Dovecot hasta abrir el buzón en modo de lectura. |

En la prueba de IMAP, Zabbix detectó la falla en 7.68 s desde la orden de parada. Abrir el buzón tomó 0.91 s desde la orden de arranque y Zabbix volvió a OK 10.44 s después de esa orden. El ensayo midió la recuperación del servicio en una VM existente.

## Registrar la prueba de reconstrucción

1. Graba desde un clon limpio y registra el commit y la hora antes de `make up`. Conserva la duración del comando y la hora en que el portal responde y aparecen los cinco nodos activos en Zabbix. Mantén las credenciales fuera de la grabación.
2. Mide un segundo `make up` desde el mismo clon. Guarda el resumen de cambios de OpenTofu y Ansible. Si ensayas una falla, registra la hora de detección y la primera comprobación funcional satisfactoria.
3. Guarda el reporte de costos y el inventario de Azure del clon antes de medir `make down`. Comprueba después que desaparecieron las cuatro VM locales y el grupo de recursos del clon.

La evidencia de rendimiento ya disponible incluye los [datos de Locust y Zabbix](docs/rendimiento/locust-zabbix-2026-12-10.json) y su [gráfica](docs/rendimiento/locust-zabbix-2026-12-10.png).
