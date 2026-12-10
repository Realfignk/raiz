from datetime import date
from flask import Flask, jsonify, redirect, request, session, url_for
from authlib.integrations.base_client.errors import OAuthError
from authlib.integrations.flask_client import OAuth
import os
import psycopg2

app = Flask(__name__)

app.config.update(
    SECRET_KEY=os.environ["FLASK_SECRET_KEY"],
    SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
)

issuer = os.environ["OIDC_ISSUER"].rstrip("/")
oauth = OAuth(app)
keycloak = oauth.register(
    name="keycloak",
    client_id=os.environ["OIDC_CLIENT_ID"],
    client_secret=os.environ["OIDC_CLIENT_SECRET"],
    server_metadata_url=f"{issuer}/.well-known/openid-configuration",
    client_kwargs={"scope": "openid profile"},
)


@app.get("/login")
def login():
    return keycloak.authorize_redirect(os.environ["OIDC_REDIRECT_URI"])


@app.get("/oidc/callback")
def oidc_callback():
    try:
        token = keycloak.authorize_access_token()
    except OAuthError:
        return jsonify(error="No se pudo completar el inicio de sesión"), 401

    identidad = token["userinfo"]
    session.clear()
    session["usuario"] = {
        "sub": identidad["sub"],
        "nombre": identidad.get("preferred_username", identidad["sub"]),
    }
    return redirect(url_for("mi_sesion"))


@app.get("/mi-sesion")
def mi_sesion():
    if "usuario" not in session:
        return jsonify(error="Inicia sesión en /login"), 401
    return jsonify(usuario=session["usuario"])

DB_URL = os.environ.get("DATABASE_URL")

def get_conn():
    return psycopg2.connect(DB_URL)

def init_db():
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SET LOCAL lock_timeout = '5s'")
            cur.execute("""
                CREATE TABLE IF NOT EXISTS lotes (
                    id SERIAL PRIMARY KEY,
                    lote VARCHAR(64) NOT NULL,
                    planta VARCHAR(32) NOT NULL,
                    humedad NUMERIC(4,2),
                    puntaje_catacion NUMERIC(4,2),
                    creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)
            cur.execute("""
                ALTER TABLE lotes
                    ADD COLUMN IF NOT EXISTS fecha_inicio_proceso DATE,
                    ADD COLUMN IF NOT EXISTS fecha_fin_proceso DATE,
                    ADD COLUMN IF NOT EXISTS responsable VARCHAR(255)
            """)


@app.cli.command("init-db")
def init_db_command():
    init_db()


def fecha_opcional(data, field):
    value = data.get(field)
    return date.fromisoformat(value) if value is not None else None


@app.route("/")
def index():
    return jsonify({"servicio": "Portal Trazabilidad Grupo Litoral Cafe", "estado": "activo"})

@app.route("/api/lotes", methods=["GET", "POST"])
def lotes():
    if "usuario" not in session:
        return jsonify(error="Autenticación requerida"), 401
    if request.method == "POST":
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return jsonify(error="Se requiere un objeto JSON"), 400
        try:
            inicio = fecha_opcional(data, "fecha_inicio_proceso")
            fin = fecha_opcional(data, "fecha_fin_proceso")
        except (TypeError, ValueError):
            return jsonify(error="Usa fechas en formato AAAA-MM-DD"), 400
        if inicio and fin and fin < inicio:
            return jsonify(error="La fecha de fin no puede ser anterior a la de inicio"), 400
        with get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO lotes (
                    lote, planta, humedad, puntaje_catacion,
                    fecha_inicio_proceso, fecha_fin_proceso, responsable
                ) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id
                """,
                (
                    data.get("lote"), data.get("planta"), data.get("humedad"),
                    data.get("puntaje_catacion"), inicio, fin, session["usuario"]["nombre"],
                ),
            )
            return jsonify(id=cur.fetchone()[0], status="registrado"), 201

    planta = request.args.get("planta")
    lote = request.args.get("lote")
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, lote, planta, humedad, puntaje_catacion,
                   fecha_inicio_proceso, fecha_fin_proceso, responsable
            FROM lotes
            WHERE (%s IS NULL OR planta = %s) AND (%s IS NULL OR lote = %s)
            ORDER BY id
            """,
            (planta, planta, lote, lote),
        )
        rows = [
            {
                "id": row[0],
                "lote": row[1],
                "planta": row[2],
                "humedad": float(row[3]) if row[3] is not None else None,
                "puntaje_catacion": float(row[4]) if row[4] is not None else None,
                "fecha_inicio_proceso": row[5].isoformat() if row[5] is not None else None,
                "fecha_fin_proceso": row[6].isoformat() if row[6] is not None else None,
                "responsable": row[7],
            }
            for row in cur
        ]
        return jsonify(rows)


if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=5000)
