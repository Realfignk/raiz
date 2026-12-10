from locust import HttpUser, between, task
from locust.exception import StopUser

from datetime import date
from html.parser import HTMLParser
from random import uniform
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

import gevent

API = "/api/lotes"
CONSULTA = "Consulta de lote"
ALTA = "Alta de lote"
USUARIO_PRUEBA = "prueba.sso"


class FormularioKeycloak(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.en_formulario = False
        self.accion = None
        self.campos_ocultos = {}
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        atributos = dict(attrs)
        if tag == "form":
            self.en_formulario = atributos.get("id") == "kc-form-login"
            if self.en_formulario:
                self.accion = atributos.get("action")
        if self.en_formulario and tag == "input" and atributos.get("type") == "hidden" and atributos.get("name"):
            self.campos_ocultos[atributos["name"]] = atributos.get("value", "")

    def handle_endtag(self, tag):
        if tag == "form":
            self.en_formulario = False


def mismo_origen(base, destino):
    esperado = urlsplit(base)
    recibido = urlsplit(destino)
    if recibido.scheme != "https" or recibido.netloc != esperado.netloc:
        raise ValueError("El flujo OIDC redirigió fuera del origen HTTPS autorizado.")
    return destino


def seguir_redirecciones(session, base, response):
    for _ in range(10):
        if not response.is_redirect:
            return response
        target = mismo_origen(base, urljoin(response.url, response.headers["Location"]))
        response = session.get(target, timeout=15, allow_redirects=False)
    raise RuntimeError("Demasiadas redirecciones en el inicio de sesión.")


def iniciar_sesion(session, base, username, password):
    if username != USUARIO_PRUEBA:
        raise ValueError("Usa la cuenta LDAP dedicada prueba.sso.")
    mismo_origen(base, base)
    response = seguir_redirecciones(session, base, session.get(base + "/login", timeout=15, allow_redirects=False))
    form = FormularioKeycloak(response.text)
    if not form.accion:
        raise RuntimeError("Keycloak no presentó el formulario del laboratorio.")
    action = mismo_origen(base, urljoin(response.url, form.accion))
    if not urlsplit(action).path.startswith("/auth/realms/litoralcafe/login-actions/"):
        raise ValueError("Formulario de autenticación fuera del realm de prueba.")
    fields = {**form.campos_ocultos, "username": username, "password": password}
    response = seguir_redirecciones(
        session, base, session.post(action, data=fields, timeout=20, allow_redirects=False),
    )
    if response.status_code != 200 or urlsplit(response.url).path != "/mi-sesion":
        raise RuntimeError(f"El portal no inició sesión con la cuenta de prueba (HTTP {response.status_code}).")
    if response.json().get("usuario", {}).get("nombre") != username:
        raise RuntimeError("La sesión del portal pertenece a otra cuenta.")


def datos_lote(ronda, lote):
    hoy = date.today().isoformat()
    return {
        "lote": lote,
        "planta": ronda.planta,
        "humedad": 11.4,
        "puntaje_catacion": 86.5,
        "fecha_inicio_proceso": hoy,
        "fecha_fin_proceso": hoy,
    }


class TrazabilidadUser(HttpUser):
    wait_time = between(0.35, 0.85)

    def on_start(self):
        carga = getattr(self.environment, "carga_raiz", None)
        if carga is None:
            raise StopUser("Usa pruebas/ejecutar_rendimiento.py para preparar la corrida segura.")
        self.ronda = carga.ronda
        self.client.cookies.update(carga.cookies.pop())
        with self.client.get(
            API, params={"lote": self.ronda.lote_semilla, "planta": self.ronda.planta},
            name=CONSULTA, timeout=10, allow_redirects=False, catch_response=True,
        ) as response:
            if self.consulta_valida(response):
                carga.listas += 1
            else:
                response.failure(f"No se pudo preparar la consulta de prueba (HTTP {response.status_code})")
                carga.errores_inicio += 1
        carga.iniciar.wait()
        gevent.sleep(uniform(0, 1))

    def consulta_valida(self, response):
        if response.status_code != 200:
            return False
        try:
            rows = response.json()
            return (
                isinstance(rows, list)
                and len(rows) == 1
                and rows[0].get("lote") == self.ronda.lote_semilla
                and rows[0].get("responsable") == USUARIO_PRUEBA
            )
        except (ValueError, AttributeError):
            return False

    @task(3)
    def consultar_lote(self):
        with self.client.get(
            API, params={"planta": self.ronda.planta, "lote": self.ronda.lote_semilla},
            name=CONSULTA, timeout=10, allow_redirects=False, catch_response=True,
        ) as response:
            if not self.consulta_valida(response):
                response.failure(f"Consulta sintética inválida (HTTP {response.status_code})")

    @task(1)
    def registrar_lote(self):
        lote = self.ronda.prefijo + uuid4().hex
        with self.client.post(
            API, json=datos_lote(self.ronda, lote),
            name=ALTA, timeout=10, allow_redirects=False, catch_response=True,
        ) as response:
            if response.status_code != 201:
                response.failure(f"Alta sintética rechazada (HTTP {response.status_code})")
                return
            try:
                if not isinstance(response.json()["id"], int):
                    response.failure("El alta sintética no devolvió un ID válido")
            except (ValueError, KeyError, TypeError):
                response.failure("La respuesta del alta sintética no es válida")


if __name__ == "__main__":
    raise SystemExit("Ejecuta pruebas/ejecutar_rendimiento.py para iniciar, medir y retirar los lotes sintéticos.")
