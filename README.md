# RAÍZ como código

Laboratorio de Grupo Litoral Café con cuatro VM KVM y un portal HTTPS en Azure. OpenTofu administra las VM y los recursos de nube. Ansible configura DNS, OpenLDAP, Keycloak, Zabbix, correo, el NAS de Coatepec y los respaldos. Docker Compose levanta los servicios de Xalapa y el portal con PostgreSQL.

## Antes de clonar

- Usa un hipervisor **Linux amd64 con KVM/libvirt dedicado**. Las cuatro VM reservan 8 GiB de RAM en total. Deja memoria adicional para el host y espacio para los discos virtuales y las ISO. Ejecuta los comandos desde ese hipervisor, con acceso a `qemu:///system` y un pool de libvirt activo y escribible.
- Mantén la red de administración del clon separada de la del laboratorio actual. El inventario usa IP fijas en `10.10.0.0/16` y la red Azure usa `10.20.0.0/16`. No deben solaparse con redes a las que necesites acceder desde el controlador. Conserva libre el nombre `raiz-int-net` en el hipervisor.
- Instala Git, Make, Bash, OpenTofu, Azure CLI, Python 3 con `venv`, cliente OpenSSH, OpenSSL, WireGuard y `genisoimage` con `isoinfo`. Ten a mano la ISO amd64 de evaluación en inglés de Windows Server 2025 con Desktop Experience en el índice 2 y una ISO VirtIO con los controladores `viostor` y `NetKVM` para `2k25/amd64`.
- Usa credenciales de Azure con permiso para crear y eliminar un grupo de recursos dedicado. Comprueba la cuota de la región para dos vCPU y la disponibilidad de `Standard_B2als_v2`. Escoge una etiqueta DNS nueva en esa región e identifica la IPv4 pública de salida del controlador Ansible para autorizar SSH.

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
- La validación aislada de `make up` dos veces y `make down` se realizó con proveedores simulados. El ciclo integral con recursos reales queda por ejecutar en un hipervisor independiente con capacidad suficiente.
