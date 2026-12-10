"""Genera credenciales nuevas y locales para una copia de RAÍZ."""

from base64 import b64encode, urlsafe_b64encode
from hashlib import sha1
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory


RAIZ = Path(__file__).resolve().parents[1]


def ejecutar(*argv, entrada=None):
    result = subprocess.run(argv, input=entrada, text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError(f"{argv[0]} falló al generar las credenciales (código {result.returncode}).")
    return result.stdout.strip()


def hash_ldap(clave):
    sal = secrets.token_bytes(16)
    return "{SSHA}" + b64encode(sha1(clave.encode() + sal).digest() + sal).decode()


def generar():
    privado = RAIZ / ".raiz"
    destino_vault = RAIZ / "configuracion/group_vars/all/vault.yml"
    archivos = {
        "vault.yml": destino_vault,
        "vault-pass": RAIZ / ".vault_pass",
        "id_ed25519": privado / "id_ed25519",
        "id_ed25519.pub": privado / "id_ed25519.pub",
        "cuentas-prueba.json": privado / "cuentas-prueba.json",
    }
    if any(path.exists() or path.is_symlink() for path in archivos.values()):
        raise RuntimeError("Ya existen credenciales de RAÍZ. Usa un clon limpio para generar otro entorno.")

    privado.mkdir(mode=0o700, exist_ok=True)
    with TemporaryDirectory(dir=privado) as tmp:
        temporal = Path(tmp)
        (temporal / "vault-pass").write_text(secrets.token_hex(32) + "\n")
        ejecutar("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "raiz-ansible",
                 "-f", str(temporal / "id_ed25519"))

        nombres = (
            "vault_db_pw", "vault_flask_secret_key", "vault_keycloak_admin_pw",
            "vault_ldap_admin_pw", "vault_monitoreo_oidc_secret", "vault_oidc_secret",
            "vault_portal_prueba_password", "vault_raiz_keycloak_automation_secret",
            "vault_raiz_ldap_bind_password", "vault_raiz_samba_prueba_password",
            "vault_raiz_sso_password", "vault_zabbix_admin_password", "vault_zabbix_db_pw",
            "vault_zabbix_prueba_password",
        )
        valores = {nombre: secrets.token_hex(24) for nombre in nombres}
        valores.update(
            vault_monitoreo_cookie_secret=urlsafe_b64encode(secrets.token_bytes(32)).decode(),
            vault_win_admin_password="Rz!9" + secrets.token_hex(20),
            vault_win_dsrm_password="Rz!9" + secrets.token_hex(20),
            vault_raiz_ldap_bind_hash=hash_ldap(valores["vault_raiz_ldap_bind_password"]),
            vault_raiz_sso_hash=hash_ldap(valores["vault_raiz_sso_password"]),
        )
        for sede in ("nube", "xal"):
            clave = ejecutar("wg", "genkey")
            valores[f"vault_wg_{sede}_private_key"] = clave
            valores[f"vault_wg_{sede}_public_key"] = ejecutar("wg", "pubkey", entrada=clave + "\n")

        buzones = {nombre: secrets.token_hex(24) for nombre in ("raiz-mail-a", "raiz-mail-b")}
        valores["vault_raiz_correo_pruebas"] = {
            nombre: ejecutar("openssl", "passwd", "-6", "-stdin", entrada=clave + "\n")
            for nombre, clave in buzones.items()
        }
        cuentas = {
            "usuario": "prueba.sso",
            "clave": valores["vault_raiz_sso_password"],
            "correo": buzones,
            "samba": {"usuario": "raiz-smb-prueba", "clave": valores["vault_raiz_samba_prueba_password"]},
        }
        (temporal / "cuentas-prueba.json").write_text(json.dumps(cuentas, indent=2) + "\n")
        ejecutar("ansible-vault", "encrypt", "--vault-password-file", str(temporal / "vault-pass"),
                 "--output", str(temporal / "vault.yml"), "-", entrada=json.dumps(valores))

        publicados = []
        try:
            for nombre, destino in archivos.items():
                destino.hardlink_to(temporal / nombre)
                publicados.append(destino)
        except OSError:
            for destino in publicados:
                destino.unlink()
            raise


if __name__ == "__main__":
    os.umask(0o077)
    try:
        generar()
    except (OSError, RuntimeError) as error:
        sys.exit(str(error))
    print("Se generaron el Vault local, la identidad SSH y las cuentas de prueba en archivos ignorados por Git.")
