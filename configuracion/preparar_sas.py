"""Reutiliza la autorización de escritura del contenedor de respaldos."""

import argparse
from datetime import datetime, timedelta, timezone
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile


def preparar_sas(cache, force):
    conexion = os.environ["AZURE_STORAGE_CONNECTION_STRING"]
    huella = sha256(conexion.encode()).hexdigest()
    cache.parent.mkdir(mode=0o700, parents=True, exist_ok=True)

    with cache.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        ahora = datetime.now(timezone.utc)

        if not force:
            try:
                datos = json.loads(cache.read_text(encoding="utf-8"))
                vence = datetime.fromisoformat(datos["vence"])
                sas = datos["sas"]
                if (
                    datos["huella"] == huella and isinstance(sas, str) and sas
                    and vence > ahora + timedelta(days=1)
                ):
                    return sas
            except (FileNotFoundError, ValueError, KeyError, TypeError):
                pass

        vence = (ahora + timedelta(days=6)).replace(second=0, microsecond=0)
        resultado = subprocess.run(
            ["az", "storage", "container", "generate-sas", "--name", "respaldos-trazabilidad",
             "--permissions", "c", "--expiry", vence.strftime("%Y-%m-%dT%H:%MZ"), "--https-only",
             "--auth-mode", "key", "--only-show-errors", "-o", "tsv"],
            capture_output=True, text=True, check=False,
        )
        sas = resultado.stdout.strip()
        if resultado.returncode or not sas:
            raise RuntimeError("Azure CLI no pudo generar el SAS de respaldos.")

        temporal = NamedTemporaryFile(mode="w", encoding="utf-8", dir=cache.parent, delete=False)
        archivo = Path(temporal.name)
        try:
            with temporal:
                json.dump({"huella": huella, "sas": sas, "vence": vence.isoformat()}, temporal)
            archivo.replace(cache)
        finally:
            archivo.unlink(missing_ok=True)

        return sas


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        print(preparar_sas(args.cache, args.force))
    except (KeyError, OSError, RuntimeError) as error:
        sys.exit(str(error))
