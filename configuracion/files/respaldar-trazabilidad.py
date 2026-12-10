#!/usr/bin/python3
import hashlib
import http.client
import json
import os
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from email.utils import formatdate
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

NAS = Path("/srv/nas")
DESTINO = NAS / "respaldos_bd"
CONFIG = Path("/etc/raiz-respaldos")
CLIENTE = Path("/usr/lib/postgresql/16/bin")


def publicar(archivo, sha256):
    blob = json.loads((CONFIG / "blob.json").read_text())
    url = (
        f"https://{blob['cuenta']}.blob.core.windows.net/"
        f"{blob['contenedor']}/{quote(archivo.name)}?{blob['sas']}"
    )
    headers = {
        "Content-Length": str(archivo.stat().st_size),
        "Content-Type": "application/octet-stream",
        "If-None-Match": "*",
        "x-ms-blob-type": "BlockBlob",
        "x-ms-meta-sha256": sha256,
        "x-ms-version": "2023-11-03",
    }
    for intento in range(3):
        try:
            headers["x-ms-date"] = formatdate(usegmt=True)
            with archivo.open("rb") as datos:
                with urlopen(Request(url, data=datos, headers=headers, method="PUT"), timeout=120) as respuesta:
                    if respuesta.status != 201:
                        raise RuntimeError(f"Azure devolvió HTTP {respuesta.status}")
            return
        except HTTPError as error:
            if error.code not in {408, 429, 500, 502, 503, 504} or intento == 2:
                codigo = error.headers.get("x-ms-error-code", "")
                raise RuntimeError(f"Azure Blob devolvió HTTP {error.code} {codigo}") from None
        except (URLError, TimeoutError, http.client.HTTPException, ConnectionError):
            if intento == 2:
                raise RuntimeError("No se pudo conectar con Azure Blob") from None
        time.sleep(2 ** intento)


def main():
    os.umask(0o077)
    subprocess.run(
        ["findmnt", "--noheadings", "--mountpoint", str(NAS), "--types", "ext4"],
        check=True, stdout=subprocess.DEVNULL,
    )
    fecha = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    with tempfile.NamedTemporaryFile(dir=DESTINO, prefix=".trazabilidad_", suffix=".tmp") as temporal:
        subprocess.run(
            [str(CLIENTE / "pg_dump"), "--host=10.20.1.10", "--username=raiz_user",
             "--no-password", "--format=custom", "--file", temporal.name, "trazabilidad"],
            env={**os.environ, "PGPASSFILE": str(CONFIG / "pgpass"), "PGCONNECT_TIMEOUT": "10"},
            check=True,
        )
        subprocess.run(
            [str(CLIENTE / "pg_restore"), "--list", temporal.name],
            stdout=subprocess.DEVNULL, check=True,
        )
        with open(temporal.name, "rb") as datos:
            sha256 = hashlib.file_digest(datos, "sha256").hexdigest()
            os.fsync(datos.fileno())
        sufijo = Path(temporal.name).stem.removeprefix(".trazabilidad_")
        copia = DESTINO / f"trazabilidad_{fecha}_{sufijo}.dump"
        # Conserva el archivo validado en el NAS aunque falle la publicación remota.
        os.link(temporal.name, copia)
        print(f"NAS: {copia.name} bytes={copia.stat().st_size} sha256={sha256}", flush=True)

    publicar(copia, sha256)
    print(f"Azure Blob: {copia.name} sha256={sha256}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"Respaldo incompleto: {error}")
