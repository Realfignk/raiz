#!/usr/bin/python3
import json
import secrets
import sys
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

KC = "http://127.0.0.1:8080"
ZBX = "http://127.0.0.1:8081/api_jsonrpc.php"
REALM = "litoralcafe"
CLIENT = "raiz-ansible"
USER = "prueba.sso"
LDAP_NAME = "RAIZ OpenLDAP"
GROUP = "RAIZ-SSO-Lectura"
changes = []


def request(url, method="GET", data=None, token=None, form=False):
    headers = {}
    if token:
        headers["Authorization"] = "Bearer " + token
    if data is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded" if form else "application/json"
        data = (urlencode(data) if form else json.dumps(data)).encode()
    try:
        with urlopen(Request(url, data=data, headers=headers, method=method), timeout=25) as response:
            raw = response.read()
            return json.loads(raw) if raw else None
    except HTTPError as error:
        raise RuntimeError(f"{method} {url.split('?')[0]}: HTTP {error.code}") from None


def token(realm, values):
    return request(f"{KC}/realms/{realm}/protocol/openid-connect/token", "POST", values, form=True)["access_token"]


def collection(path, query=None):
    return f"{path}?{urlencode(query)}" if query else path


def kc(path="", method="GET", data=None, access=None, realm=REALM):
    return request(f"{KC}/admin/realms/{realm}{path}", method, data, access)


def one(records, description):
    if len(records) != 1:
        raise RuntimeError(f"Se esperaba un único {description}, se encontraron {len(records)}.")
    return records[0]


def administration(credentials):
    grant = {"grant_type": "client_credentials", "client_id": CLIENT,
             "client_secret": credentials["automation"]}
    try:
        return token(REALM, grant), None
    except RuntimeError:
        admin = token("master", {"grant_type": "password", "client_id": "admin-cli",
                                "username": "admin", "password": credentials["bootstrap"]})
    path = collection("/clients", {"clientId": CLIENT})
    candidates = kc(path, access=admin)
    if not candidates:
        kc("/clients", "POST", {
            "clientId": CLIENT, "name": "Automatización de identidad RAIZ",
            "protocol": "openid-connect", "enabled": True,
            "secret": credentials["automation"], "clientAuthenticatorType": "client-secret",
            "serviceAccountsEnabled": True, "standardFlowEnabled": False,
            "directAccessGrantsEnabled": False, "publicClient": False,
        }, admin)
        changes.append("cliente de automatización limitado al realm litoralcafe")
    client_id = one(kc(path, access=admin), CLIENT)["id"]
    service_user = kc(f"/clients/{client_id}/service-account-user", access=admin)["id"]
    manager = one(kc(collection("/clients", {"clientId": "realm-management"}), access=admin),
                  "cliente realm-management")["id"]
    mappings = f"/users/{service_user}/role-mappings/clients/{manager}"
    required = ("manage-realm", "manage-users", "manage-clients")
    granted = {item["name"] for item in kc(mappings, access=admin)}
    missing = [kc(f"/clients/{manager}/roles/{role}", access=admin) for role in required if role not in granted]
    if missing:
        kc(mappings, "POST", missing, admin)
        changes.append("roles de administración delegados solo para litoralcafe")
    return token(REALM, grant), admin


def configure_ldap(access, password):
    realm_id = kc(access=access)["id"]
    settings = {
        "enabled": "true", "priority": "0", "vendor": "other", "editMode": "READ_ONLY",
        "importEnabled": "true", "syncRegistrations": "false", "trustEmail": "true",
        "usernameLDAPAttribute": "uid", "rdnLDAPAttribute": "uid", "uuidLDAPAttribute": "entryUUID",
        "userObjectClasses": "inetOrgPerson", "connectionUrl": "ldap://10.10.1.10:389",
        "startTls": "true", "connectionPooling": "false", "useTruststoreSpi": "always",
        "usersDn": "ou=personas,dc=litoralcafe,dc=mx", "searchScope": "2", "authType": "simple",
        "bindDn": "uid=keycloak,ou=servicios,dc=litoralcafe,dc=mx", "bindCredential": password,
        "pagination": "true", "batchSizeForSync": "100", "fullSyncPeriod": "-1",
        "changedSyncPeriod": "-1", "cachePolicy": "DEFAULT",
    }
    component = {
        "name": LDAP_NAME, "parentId": realm_id, "providerType": "org.keycloak.storage.UserStorageProvider",
        "providerId": "ldap", "config": {key: [value] for key, value in settings.items()},
    }
    path = collection("/components", {"name": LDAP_NAME, "type": component["providerType"]})
    current = kc(path, access=access)
    if not current:
        kc("/components", "POST", component, access)
        changes.append("federación OpenLDAP StartTLS")
    current = one(kc(path, access=access), "proveedor LDAP")
    provider = current["id"]
    if any(current["config"].get(key) != value for key, value in component["config"].items()
           if key != "bindCredential"):
        kc(f"/components/{provider}", "PUT", {"id": provider, **component}, access)
        changes.append("configuración del proveedor LDAP")
    user_path = collection("/users", {"username": USER, "exact": "true"})
    users = kc(user_path, access=access)
    if not users:
        kc(f"/user-storage/{provider}/sync?action=triggerFullSync", "POST", access=access)
        users = kc(user_path, access=access)
    user = one(users, "usuario de prueba federado")
    if user.get("federationLink") != provider:
        raise RuntimeError("La cuenta de prueba no corresponde al proveedor LDAP.")
    return user["username"]


def protect_master(access):
    """Protege un realm master recién aprovisionado durante su inicialización."""
    alias = "RAIZ administradores con OTP"

    def master(path="", method="GET", data=None):
        return kc(path, method, data, access, realm="master")

    if not any(flow["alias"] == alias for flow in master("/authentication/flows")):
        master("/authentication/flows/browser/copy", "POST", {"newName": alias})
    path = "/authentication/flows/" + quote(alias, safe="") + "/executions"
    executions = master(path)
    conditional = one([row for row in executions if row.get("authenticationFlow") and
                       row["displayName"].endswith(("Conditional OTP", "Conditional 2FA"))],
                      "subflujo administrativo OTP")
    configured = one([row for row in executions if row.get("providerId") == "conditional-user-configured"],
                     "condición de credencial previa")
    otp = one([row for row in executions if row.get("providerId") == "auth-otp-form"],
              "formulario OTP")
    username = one([row for row in executions if row.get("providerId") == "auth-username-password-form"],
                   "formulario de contraseña")
    if executions.index(username) > executions.index(conditional):
        master(f"/authentication/executions/{username['id']}/raise-priority", "POST")
        ordered = [row["id"] for row in master(path)]
        if ordered.index(username["id"]) > ordered.index(conditional["id"]):
            raise RuntimeError("No se pudo ordenar el formulario de contraseña antes de OTP.")
    for execution, requirement in ((conditional, "REQUIRED"), (configured, "DISABLED"), (otp, "REQUIRED")):
        if execution["requirement"] != requirement:
            master(path, "PUT", {"id": execution["id"], "requirement": requirement})
    if master()["browserFlow"] != alias:
        master(method="PUT", data={"browserFlow": alias})
        changes.append("MFA obligatorio para los administradores de master")
    cli = one(master("/clients?clientId=admin-cli"), "cliente administrativo")
    if cli.get("directAccessGrantsEnabled"):
        master(f"/clients/{cli['id']}", "PUT", {"directAccessGrantsEnabled": False})
        changes.append("bloqueo del acceso administrativo con solo contraseña")


def configure_zabbix(password, local_password=None):
    def api(method, params, access=None):
        payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        result = request(ZBX, "POST", payload, access)
        if "error" in result:
            error = result["error"]
            detail = "" if method.startswith("user.") else error.get("data", "")
            raise RuntimeError(f"Zabbix {method}: {error['message']} {detail}".strip())
        return result["result"]

    access = api("user.login", {"username": "Admin", "password": password})

    def call(method, params):
        return api(method, params, access)

    local = local_password is not None
    host_group = "Zabbix servers" if local else "RAIZ"
    user_group = "RAIZ-Lectura" if local else GROUP
    username = "prueba.portal" if local else USER

    try:
        group = one(call("hostgroup.get", {"output": ["groupid"], "filter": {"name": host_group}}),
                    f"grupo de hosts {host_group}")["groupid"]
        rights = [{"id": group, "permission": 2}]
        groups = call("usergroup.get", {"output": ["usrgrpid"], "filter": {"name": user_group},
                                       "selectHostGroupRights": "extend"})
        if not groups:
            group_id = call("usergroup.create", {"name": user_group, "hostgroup_rights": rights})["usrgrpids"][0]
            changes.append(f"grupo Zabbix {user_group} de solo lectura")
        else:
            existing = one(groups, user_group)
            group_id = existing["usrgrpid"]
            if existing["hostgroup_rights"] != [{"id": str(group), "permission": "2"}]:
                call("usergroup.update", {"usrgrpid": group_id, "hostgroup_rights": rights})
                changes.append(f"permisos Zabbix del grupo {user_group}")

        users = call("user.get", {"output": ["userid", "roleid"], "filter": {"username": username},
                                  "selectUsrgrps": ["usrgrpid"]})
        role = one(call("role.get", {"output": ["roleid"], "filter": {"name": "User role"}}),
                   "rol Zabbix de usuario")["roleid"]
        membership = {"roleid": role, "usrgrps": [{"usrgrpid": group_id}]}
        if not users:
            call("user.create", {"username": username, "name": "Prueba",
                                 "surname": "Portal RAIZ" if local else "SSO RAIZ",
                                 "passwd": local_password if local else secrets.token_urlsafe(36), **membership})
            changes.append(f"usuario Zabbix de solo lectura {username}")
        elif local:
            existing = one(users, username)
            if existing["roleid"] != role or existing["usrgrps"] != membership["usrgrps"]:
                call("user.update", {"userid": existing["userid"], **membership})
                changes.append(f"permisos Zabbix de {username}")

        if local:
            return
        settings = {"http_auth_enabled": 1, "http_login_form": 0, "http_case_sensitive": 1}
        existing = call("authentication.get", {"output": list(settings)})
        if any(int(existing.get(key, 0)) != value for key, value in settings.items()):
            call("authentication.update", settings)
            changes.append("autenticación HTTP de Zabbix desde el proxy de confianza")
    finally:
        call("user.logout", [])


try:
    inputs = json.load(sys.stdin)
    if sys.argv[1:] == ["zabbix-lectura"]:
        configure_zabbix(inputs["zabbix"], inputs["usuario_local"])
        account = "prueba.portal"
    else:
        access, bootstrap_admin = administration(inputs)
        account = configure_ldap(access, inputs["bind"])
        configure_zabbix(inputs["zabbix"])
        if bootstrap_admin:
            protect_master(bootstrap_admin)
    print(json.dumps({"cambios": changes, "cuenta": account}))
except (RuntimeError, OSError, ValueError, KeyError) as error:
    sys.exit(str(error))
