#!/usr/bin/env python3
# Locust configura gevent antes de cargar requests y ssl.
from load_test import ALTA, API, CONSULTA, TrazabilidadUser, datos_lote, iniciar_sesion

import argparse
from dataclasses import dataclass
from pathlib import Path
import json
import re
import signal
import socket
import subprocess
import sys
import time
from types import SimpleNamespace
from urllib.parse import urlsplit
from uuid import uuid4

from gevent import sleep
from gevent.event import Event
from gevent.pool import Pool
from locust.env import Environment
import requests

SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", "-o", "StrictHostKeyChecking=yes", "-o", "UpdateHostKeys=no"]
DB = "sudo -n docker exec -i nube-db01 psql -XAtq -v ON_ERROR_STOP=1 -U raiz_user -d trazabilidad"
ZBX = (
    """sudo -n docker exec -i hq-xal-mon-db sh -c """
    """'exec psql -XAtq -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB"'"""
)
UMBRAL_GET = 500
UMBRAL_POST = 750
UMBRAL_ERROR = 1.0


@dataclass(frozen=True)
class Ronda:
    clave: str
    cuenta: str

    @property
    def planta(self):
        return "PERF-" + self.clave

    @property
    def prefijo(self):
        return f"RAIZ-PERF-{self.clave}-"

    @property
    def lote_semilla(self):
        return self.prefijo + "SEMILLA"

    @property
    def filtro(self):
        return f"planta='{self.planta}' AND starts_with(lote, '{self.prefijo}') AND responsable='{self.cuenta}'"


def sql(host, command, statement):
    result = subprocess.run(
        SSH + [f"ansible@{host}", command], input=statement, capture_output=True,
        text=True, timeout=20, check=True,
    )
    return result.stdout.strip()


def huella(ip):
    query = """
    BEGIN READ ONLY;
    SELECT json_build_object('registros', count(*),
           'huella_md5', md5(COALESCE(string_agg(md5(to_jsonb(l)::text), '' ORDER BY id), '')))::text
    FROM lotes l;
    ROLLBACK;
    """
    return json.loads(sql(ip, DB, query))


def registrar_semilla(session, portal, ronda):
    existing = session.get(
        portal + API, params={"lote": ronda.lote_semilla, "planta": ronda.planta}, timeout=15,
    )
    if existing.status_code != 200 or existing.json() != []:
        raise RuntimeError("El identificador de la corrida no está libre.")
    response = session.post(portal + API, json=datos_lote(ronda, ronda.lote_semilla), timeout=15)
    if response.status_code != 201:
        raise RuntimeError(f"No se pudo crear el lote semilla (HTTP {response.status_code}).")


def obtener_cookies(portal, credencial):
    with requests.Session() as session:
        iniciar_sesion(session, portal, credencial["usuario"], credencial["clave"])
        return session.cookies.copy()


def resumir(entry):
    requests_count = entry.num_requests
    return {
        "solicitudes": requests_count,
        "fallos": entry.num_failures,
        "p50_ms": entry.get_response_time_percentile(0.50) if requests_count else None,
        "p95_ms": entry.get_response_time_percentile(0.95) if requests_count else None,
        "p99_ms": entry.get_response_time_percentile(0.99) if requests_count else None,
    }


def medir_etapa(portal, users, seconds, cookies, ronda):
    env = Environment(user_classes=[TrazabilidadUser], host=portal, stop_timeout=12)
    env.carga_raiz = SimpleNamespace(
        ronda=ronda, cookies=[cookie.copy() for cookie in cookies[:users]],
        listas=0, errores_inicio=0, iniciar=Event(),
    )
    runner = env.create_local_runner()
    try:
        runner.start(users, spawn_rate=min(users, 20))
        deadline = time.monotonic() + 55
        while env.carga_raiz.listas != users:
            if env.carga_raiz.errores_inicio or time.monotonic() > deadline:
                raise RuntimeError(f"No se pudieron preparar las {users} sesiones de carga.")
            sleep(0.2)

        env.stats.reset_all()
        inicio = time.time()
        proceso_inicio = time.process_time()
        monotonic_start = time.monotonic()
        env.carga_raiz.iniciar.set()
        detener = False
        last_requests = last_failures = 0
        while time.monotonic() - monotonic_start < seconds:
            sleep(min(5, max(0, seconds - (time.monotonic() - monotonic_start))))
            count = env.stats.total.num_requests
            fails = env.stats.total.num_failures
            interval = count - last_requests
            if interval >= 30 and 100 * (fails - last_failures) / interval >= 5:
                detener = True
                break
            last_requests, last_failures = count, fails

        runner.stop()
        fin = time.time()
        elapsed = time.monotonic() - monotonic_start
        lectura = resumir(env.stats.get(CONSULTA, "GET"))
        alta = resumir(env.stats.get(ALTA, "POST"))
        total = resumir(env.stats.total)
        error_rate = 100 * total["fallos"] / total["solicitudes"] if total["solicitudes"] else 100
        cumple = (
            not detener and error_rate < UMBRAL_ERROR
            and lectura["p95_ms"] is not None and lectura["p95_ms"] <= UMBRAL_GET
            and alta["p95_ms"] is not None and alta["p95_ms"] <= UMBRAL_POST
        )
        return {
            "usuarios": users, "inicio_unix": inicio, "fin_unix": fin, "duracion_segundos": round(elapsed, 2),
            "solicitudes_por_segundo": round(total["solicitudes"] / elapsed, 2),
            "error_pct": round(error_rate, 3), "consulta": lectura, "alta": alta, "total": total,
            "cpu_generador_pct_un_nucleo": round(100 * (time.process_time() - proceso_inicio) / elapsed, 1),
            "cumple": cumple, "interrumpida_por_errores": detener,
            "errores_locust": [
                {"operacion": entry.name, "error": str(entry.error), "ocurrencias": entry.occurrences}
                for entry in env.stats.errors.values()
            ],
        }
    finally:
        runner.quit()


def telemetria(zabbix_ip, start, end):
    query = f"""
    BEGIN READ ONLY;
    SELECT COALESCE(json_agg(json_build_object('metrica',i.key_, 'tiempo', sample.clock,
                             'valor', sample.value) ORDER BY sample.clock), '[]'::json)::text
    FROM items i JOIN hosts h USING (hostid) JOIN history sample ON sample.itemid=i.itemid
    WHERE h.host='nube-app01' AND i.key_ IN ('system.cpu.util[,idle]',
        'system.cpu.load[all,avg1]', 'vm.memory.size[pavailable]')
      AND sample.clock BETWEEN {int(start)} AND {int(end)};
    ROLLBACK;
    """
    return json.loads(sql(zabbix_ip, ZBX, query))


def limpiar(args, ronda):
    query = f"""WITH eliminados AS (DELETE FROM lotes WHERE {ronda.filtro} RETURNING 1)
                 SELECT count(*) FROM eliminados;"""
    return int(sql(args.nube, DB, query))


def guardar(resultados, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(resultados, ensure_ascii=False, indent=2) + "\n")
    temporary.replace(path)


def manejar_senal(_signal, _frame):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description="Mide consultas y altas HTTPS y retira los lotes de prueba.")
    parser.add_argument("--nube", required=True, help="IP SSH de la VM Azure de RAÍZ.")
    parser.add_argument("--portal", required=True, help="Origen HTTPS del portal de RAÍZ.")
    parser.add_argument("--zabbix", default="10.10.1.10", help="IP SSH de la VM Zabbix de RAÍZ.")
    parser.add_argument("--niveles", nargs="+", type=int, default=[8, 24, 48, 84, 126, 168])
    parser.add_argument("--segundos", type=int, default=95)
    parser.add_argument("--salida", type=Path, required=True)
    parser.add_argument("--cuenta", type=Path,
                        default=Path.home() / ".local/share/raiz-identidad/cuenta-prueba.json")
    args = parser.parse_args()
    if args.niveles != sorted(set(args.niveles)) or min(args.niveles) < 1 or args.segundos < 5:
        parser.error("Los niveles deben ser crecientes, positivos y las etapas de al menos cinco segundos.")
    if not all(re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}", ip) for ip in (args.nube, args.zabbix)):
        parser.error("Indica direcciones IPv4 de laboratorio.")
    portal = urlsplit(args.portal)
    if portal.scheme != "https" or not portal.hostname or args.portal != f"https://{portal.hostname}":
        parser.error("Indica la URL HTTPS del portal sin puerto ni ruta.")
    try:
        ips_portal = set(socket.gethostbyname_ex(portal.hostname)[2])
    except socket.gaierror:
        parser.error("No se pudo resolver el nombre público del portal.")
    if ips_portal != {args.nube}:
        parser.error("El nombre del portal debe resolver a la IP de la VM Azure que se valida y limpia por SSH.")
    if args.cuenta.stat().st_mode & 0o077:
        parser.error("El archivo de credenciales requiere permisos privados.")
    if args.salida.exists():
        parser.error("Elige una ruta de salida nueva.")
    credencial = json.loads(args.cuenta.read_text())
    if credencial["usuario"] != "prueba.sso":
        parser.error("La cuenta debe ser la cuenta de prueba del directorio.")
    ronda = Ronda(uuid4().hex[:12], credencial["usuario"])
    if sql(args.nube, DB, f"SELECT count(*) FROM lotes WHERE planta='{ronda.planta}';") != "0":
        raise RuntimeError("Ya existen registros para el identificador generado. La prueba no se inició.")
    baseline = huella(args.nube)
    inicio = time.time()
    resultados = {
        "corrida": ronda.clave, "url": args.portal, "inicial": baseline,
        "etapas": [], "telemetria_zabbix": [],
        "criterios": {"p95_get_ms": UMBRAL_GET, "p95_post_ms": UMBRAL_POST, "error_pct_menor_a": UMBRAL_ERROR},
    }
    guardar(resultados, args.salida)
    print(f"Corrida {ronda.clave}. Lotes preexistentes: {baseline['registros']}.", flush=True)
    signal.signal(signal.SIGTERM, manejar_senal)
    exit_status = 0

    try:
        with requests.Session() as session:
            iniciar_sesion(session, args.portal, credencial["usuario"], credencial["clave"])
            registrar_semilla(session, args.portal, ronda)
        cookies = []
        for users in args.niveles:
            print(f"Preparando {users} sesiones HTTPS para una etapa de {args.segundos} s.", flush=True)
            pool = Pool(4)
            try:
                cookies.extend(pool.map(lambda _: obtener_cookies(args.portal, credencial), range(users - len(cookies))))
            finally:
                pool.kill()
            stage = medir_etapa(args.portal, users, args.segundos, cookies, ronda)
            resultados["etapas"].append(stage)
            guardar(resultados, args.salida)
            print(f"{users:>3} usuarios: {stage['solicitudes_por_segundo']} req/s, "
                  f"p95 GET {stage['consulta']['p95_ms']} ms, POST {stage['alta']['p95_ms']} ms, "
                  f"errores {stage['error_pct']} %.", flush=True)
            if not stage["cumple"]:
                print("Fin de la escalada: se alcanzó el primer nivel fuera de los criterios.", flush=True)
                break
    except (RuntimeError, ValueError, OSError, requests.RequestException, KeyboardInterrupt) as error:
        resultados["error_carga"] = str(error) or type(error).__name__
        print(f"La prueba se detuvo: {resultados['error_carga']}", file=sys.stderr, flush=True)
        exit_status = 1
    finally:
        eliminados = limpiar(args, ronda)
        remaining = int(sql(args.nube, DB, f"SELECT count(*) FROM lotes WHERE {ronda.filtro};"))
        final = huella(args.nube)
        resultados["limpieza"] = {"eliminados": eliminados, "restantes": remaining, "final": final,
                                   "coincide_huella": bool(final == baseline and remaining == 0)}
        guardar(resultados, args.salida)
        print(f"Limpieza: {eliminados} lotes sintéticos retirados; {remaining} restantes.", flush=True)
        if not resultados["limpieza"]["coincide_huella"]:
            print("El recuento o la huella de los lotes preexistentes no coincide.", file=sys.stderr)
            exit_status = 1

    if resultados["etapas"]:
        try:
            resultados["telemetria_zabbix"] = telemetria(
                args.zabbix, inicio - 180, resultados["etapas"][-1]["fin_unix"],
            )
            resultados["inicio_base_unix"] = inicio - 180
            resultados["fin_base_unix"] = inicio
            print(f"Muestras recuperadas de Zabbix: {len(resultados['telemetria_zabbix'])}.", flush=True)
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            resultados["error_telemetria"] = type(error).__name__
            print("No se pudo recuperar la telemetría de Zabbix.", file=sys.stderr)
            exit_status = 1
        guardar(resultados, args.salida)
    return exit_status


if __name__ == "__main__":
    sys.exit(main())
