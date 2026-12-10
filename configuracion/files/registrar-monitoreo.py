#!/usr/bin/python3
import json
import secrets
import sys
from urllib.request import Request, urlopen

API = "http://127.0.0.1:8081/api_jsonrpc.php"
SERVIDOR_SMTP = "10.10.17.10"
DOMINIO = "lab.litoralcafe.mx"
HOSTS = [
    ("hq-xal-srv01", "10.10.1.10", "Linux"),
    ("ben-coa-srv01", "10.10.17.10", "Linux"),
    ("ben-hua-srv01", "10.10.33.10", "Linux"),
    ("ben-cor-dc01", "10.10.49.10", "Windows"),
    ("nube-app01", "10.20.1.10", "Linux"),
]


class Zabbix:
    def __init__(self, password):
        self.token = self.call("user.login", {"username": "Admin", "password": password})
        self.created = []

    def call(self, method, params):
        headers = {"Content-Type": "application/json-rpc"}
        if method != "user.login":
            headers["Authorization"] = "Bearer " + self.token
        payload = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": 1}).encode()
        with urlopen(Request(API, payload, headers), timeout=20) as response:
            result = json.load(response)
        if "error" in result:
            error = result["error"]
            detail = error.get("data", "") if not method.startswith("user.") else ""
            raise RuntimeError(f"{method}: {error['message']} {detail}".strip())
        return result["result"]

    def lookup(self, resource, id_field, field, value, **selection):
        query = {"output": [id_field], "filter": {field: value}, **selection}
        matches = self.call(resource + ".get", query)
        if len(matches) > 1:
            raise RuntimeError(f"Más de un {resource} coincide con {value}.")
        return matches[0][id_field] if matches else None

    def ensure(self, resource, id_field, ids_key, field, value, settings, **selection):
        object_id = self.lookup(resource, id_field, field, value, **selection)
        if object_id:
            return object_id
        result = self.call(resource + ".create", {field: value, **settings})
        self.created.append(f"{resource}: {value}")
        return result[ids_key][0]


def configure(api):
    group = api.ensure("hostgroup", "groupid", "groupids", "name", "RAIZ", {})
    templates = {
        os_name: api.lookup("template", "templateid", "host", f"{os_name} by Zabbix agent active")
        for os_name in ("Linux", "Windows")
    }
    if not all(templates.values()):
        raise RuntimeError("Faltan las plantillas oficiales de agente activo.")
    host_ids = {}
    for hostname, ip, os_name in HOSTS:
        host_ids[hostname] = api.ensure(
            "host", "hostid", "hostids", "host", hostname,
            {
                "groups": [{"groupid": group}],
                "templates": [{"templateid": templates[os_name]}],
                "interfaces": [{"type": 1, "main": 1, "useip": 1, "ip": ip, "dns": "", "port": "10050"}],
            },
        )

    coa = host_ids["ben-coa-srv01"]
    key = "net.tcp.listen[143]"
    api.ensure(
        "item", "itemid", "itemids", "key_", key,
        {"hostid": coa, "name": "Coatepec: puerto IMAP", "type": 7, "value_type": 3, "delay": "10s"},
        hostids=[coa],
    )
    trigger_name = "Coatepec: IMAP no escucha"
    trigger = api.ensure(
        "trigger", "triggerid", "triggerids", "description", trigger_name,
        {"expression": f"last(/ben-coa-srv01/{key})=0", "priority": 3},
        hostids=[coa],
    )

    smtp = api.ensure(
        "mediatype", "mediatypeid", "mediatypeids", "name", "RAIZ SMTP Coatepec",
        {
            "type": 0, "smtp_server": SERVIDOR_SMTP, "smtp_port": 25,
            "smtp_helo": "hq-xal-mon01.int.litoralcafe.mx",
            "smtp_email": f"raiz-mail-b@{DOMINIO}",
            "smtp_security": 0, "smtp_authentication": 0, "message_format": 0, "status": 0,
        },
    )
    media_status = api.call("mediatype.get", {"mediatypeids": [smtp], "output": ["status"]})[0]["status"]
    if int(media_status) != 0:
        api.call("mediatype.update", {"mediatypeid": smtp, "status": 0})
        api.created.append("mediatype habilitado: RAIZ SMTP Coatepec")
    readers = api.ensure(
        "usergroup", "usrgrpid", "usrgrpids", "name", "RAIZ-Alertas",
        {"hostgroup_rights": [{"id": group, "permission": 2}]},
    )
    user_role = api.lookup("role", "roleid", "name", "User role")
    if not user_role:
        raise RuntimeError("No se encontró el rol de usuario de Zabbix.")
    recipient = api.ensure(
        "user", "userid", "userids", "username", "raiz.alertas",
        {
            "passwd": secrets.token_urlsafe(36), "roleid": user_role, "usrgrps": [{"usrgrpid": readers}],
            "medias": [{"mediatypeid": smtp, "sendto": [f"raiz-mail-a@{DOMINIO}"],
                        "active": 0, "severity": 63, "period": "1-7,00:00-24:00"}],
        },
    )

    def message(subject):
        return {
            "operationtype": 0,
            "opmessage_usr": [{"userid": recipient}],
            "opmessage": {
                "mediatypeid": smtp, "default_msg": 0, "subject": subject,
                "message": "Host: {HOST.HOST}\nEvento: {EVENT.NAME}\nID: {EVENT.ID}\nEstado: {EVENT.STATUS}",
            },
        }

    api.ensure(
        "action", "actionid", "actionids", "name", "RAIZ: alerta IMAP de Coatepec",
        {
            "eventsource": 0, "status": 0,
            "filter": {"evaltype": 0, "conditions": [{"conditiontype": 2, "operator": 0, "value": trigger}]},
            "operations": [message("[RAIZ] Problema IMAP Coatepec")],
            "recovery_operations": [message("[RAIZ] Recuperación IMAP Coatepec")],
        },
    )
    print(json.dumps({"cambios": api.created, "hosts": sorted(host_ids), "trigger": trigger}))


try:
    client = Zabbix(sys.stdin.read().rstrip("\n"))
    try:
        configure(client)
    finally:
        client.call("user.logout", [])
except (OSError, RuntimeError, KeyError, ValueError) as error:
    sys.exit(str(error))
