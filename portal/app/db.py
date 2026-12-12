"""Base de datos puente del Portal Unico (PostgreSQL).

Guarda la tabla maestra de causas, el mapeo de identificadores entre AppFlowy y
OpenContracts, los documentos, borradores, tareas, hallazgos de IA con la decision
del juez y la bitacora de auditoria.
"""
import json
import os
import time

import bcrypt
import psycopg
from psycopg.rows import dict_row

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://lucern:lucern@localhost:5432/lucern_puente")

ESQUEMA = r"""
CREATE TABLE IF NOT EXISTS usuarios (
    id            SERIAL PRIMARY KEY,
    usuario       TEXT UNIQUE NOT NULL,
    nombre        TEXT NOT NULL,
    rol           TEXT NOT NULL CHECK (rol IN ('JUEZ','SECRETARIA','EQUIPO')),
    password_hash TEXT NOT NULL,
    activo        BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE IF NOT EXISTS causas (
    id                SERIAL PRIMARY KEY,
    numero_expediente TEXT NOT NULL UNIQUE
                      CHECK (numero_expediente ~ '^[A-Z]{2}[0-9]{2}-[A-Z]-[0-9]{4}-[0-9]{6}$'),
    demandante        TEXT NOT NULL CHECK (length(trim(demandante)) > 2),
    demandado         TEXT NOT NULL CHECK (length(trim(demandado)) > 2),
    materia           TEXT NOT NULL,
    procedimiento     TEXT NOT NULL,
    estado_procesal   TEXT NOT NULL DEFAULT 'Ingreso de libelo',
    fecha_ingreso     DATE NOT NULL,
    fecha_vencimiento DATE,
    tipo_evento       TEXT,
    responsable       TEXT,
    estado_oficio     TEXT NOT NULL DEFAULT 'Sin oficios',
    CHECK (fecha_vencimiento IS NULL OR tipo_evento IS NOT NULL),
    origen            TEXT NOT NULL DEFAULT 'portal',
    creado_por        TEXT,
    creado_en         TIMESTAMPTZ NOT NULL DEFAULT now(),
    actualizado_en    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS mapeo_ids (
    causa_id         INTEGER PRIMARY KEY REFERENCES causas(id) ON DELETE CASCADE,
    af_workspace_id  TEXT,
    af_database_id   TEXT,
    af_row_id        TEXT UNIQUE,
    oc_corpus_id     TEXT UNIQUE,
    oc_corpus_slug   TEXT,
    oc_creator_slug  TEXT,
    oc_extract_id    TEXT,
    estado_sync      TEXT NOT NULL DEFAULT 'pendiente',
    sincronizado_en  TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS documentos (
    id             SERIAL PRIMARY KEY,
    causa_id       INTEGER NOT NULL REFERENCES causas(id) ON DELETE CASCADE,
    tipo_escrito   TEXT NOT NULL,
    titulo         TEXT NOT NULL,
    archivo        TEXT,
    oc_document_id TEXT UNIQUE,
    oc_document_slug TEXT,
    subido_por     TEXT,
    subido_en      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS borradores (
    id         SERIAL PRIMARY KEY,
    causa_id   INTEGER NOT NULL REFERENCES causas(id) ON DELETE CASCADE,
    modelo     TEXT NOT NULL,
    af_view_id TEXT,
    creado_por TEXT,
    creado_en  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS tareas (
    id           SERIAL PRIMARY KEY,
    causa_id     INTEGER NOT NULL REFERENCES causas(id) ON DELETE CASCADE,
    titulo       TEXT NOT NULL,
    responsable  TEXT NOT NULL,
    directrices  TEXT,
    fecha_limite DATE,
    af_row_id    TEXT,
    creado_por   TEXT,
    creado_en    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS hallazgos (
    id                 SERIAL PRIMARY KEY,
    causa_id           INTEGER NOT NULL REFERENCES causas(id) ON DELETE CASCADE,
    oc_message_id      TEXT UNIQUE,
    oc_conversation_id TEXT,
    pregunta           TEXT,
    respuesta          TEXT NOT NULL,
    fuentes            JSONB NOT NULL DEFAULT '[]'::jsonb,
    decision           TEXT NOT NULL DEFAULT 'PENDIENTE'
                       CHECK (decision IN ('PENDIENTE','APROBADA','RECHAZADA')),
    comentario         TEXT,
    decidido_por       TEXT,
    decidido_en        TIMESTAMPTZ,
    oc_thread_id       TEXT,
    importado_en       TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS bitacora (
    id        BIGSERIAL PRIMARY KEY,
    fecha     TIMESTAMPTZ NOT NULL DEFAULT now(),
    usuario   TEXT,
    rol       TEXT,
    accion    TEXT NOT NULL,
    sistema   TEXT NOT NULL,
    causa     TEXT,
    detalle   JSONB NOT NULL DEFAULT '{}'::jsonb,
    resultado TEXT NOT NULL DEFAULT 'OK'
);

CREATE TABLE IF NOT EXISTS configuracion (
    clave TEXT PRIMARY KEY,
    valor JSONB NOT NULL
);
ALTER TABLE mapeo_ids ADD COLUMN IF NOT EXISTS oc_extract_id TEXT;
ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS primer_nombre TEXT NOT NULL DEFAULT '';
ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS segundo_nombre TEXT NOT NULL DEFAULT '';
ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS primer_apellido TEXT NOT NULL DEFAULT '';
ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS segundo_apellido TEXT NOT NULL DEFAULT '';
ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS correo TEXT NOT NULL DEFAULT '';
"""

USUARIOS_INICIALES = [
    ("juez", "Lúcia", "Elena", "Cardoso", "Mendoza", "luciacardoso@jueza.com", "JUEZ", "lucern2026"),
    ("secretaria", "Carmen", "Teresa", "Salazar", "Rojas", "carmensalazar@secretaria.com", "SECRETARIA", "lucern2026"),
    ("asistente", "Andrés", "José", "Paredes", "Vega", "andresparedes@asistente.com", "EQUIPO", "lucern2026"),
]


def nombre_corto(pn, pa):
    return " ".join(p for p in ((pn or "").strip(), (pa or "").strip()) if p)


def nombre_completo(u):
    partes = [u.get("primer_nombre"), u.get("segundo_nombre"), u.get("primer_apellido"), u.get("segundo_apellido")]
    res = " ".join(p.strip() for p in partes if p and p.strip())
    return res or u.get("nombre") or u.get("usuario") or ""


def conectar():
    return psycopg.connect(DATABASE_URL, row_factory=dict_row, autocommit=True)


def inicializar():
    for intento in range(60):
        try:
            with conectar() as c:
                c.execute(ESQUEMA)
                for usuario, pn, sn, pa, sa, correo, rol, clave in USUARIOS_INICIALES:
                    nom = nombre_corto(pn, pa)
                    h = bcrypt.hashpw(clave.encode(), bcrypt.gensalt()).decode()
                    c.execute(
                        "INSERT INTO usuarios (usuario, nombre, primer_nombre, segundo_nombre, primer_apellido, segundo_apellido, correo, rol, password_hash) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (usuario) DO NOTHING",
                        (usuario, nom, pn, sn, pa, sa, correo, rol, h),
                    )
                    # Migrar usuarios preexistentes del respaldo que aún no tenían nombres separados ni correo
                    c.execute(
                        "UPDATE usuarios SET nombre=%s, primer_nombre=%s, segundo_nombre=%s, primer_apellido=%s, segundo_apellido=%s, correo=%s "
                        "WHERE usuario=%s AND (primer_nombre='' OR correo='')",
                        (nom, pn, sn, pa, sa, correo, usuario),
                    )
            return
        except psycopg.OperationalError:
            time.sleep(2)
    raise RuntimeError("No se pudo conectar a la base de datos puente")


def q(sql, params=None):
    with conectar() as c:
        cur = c.execute(sql, params or ())
        return cur.fetchall() if cur.description else []


def q1(sql, params=None):
    filas = q(sql, params)
    return filas[0] if filas else None


def bitacora(accion, sistema, usuario=None, rol=None, causa=None, detalle=None, resultado="OK"):
    q(
        "INSERT INTO bitacora (usuario, rol, accion, sistema, causa, detalle, resultado) VALUES (%s,%s,%s,%s,%s,%s,%s)",
        (usuario, rol, accion, sistema, causa, json.dumps(detalle or {}, ensure_ascii=False, default=str), resultado),
    )


def config_get(clave, defecto=None):
    fila = q1("SELECT valor FROM configuracion WHERE clave=%s", (clave,))
    return fila["valor"] if fila else defecto


def config_set(clave, valor):
    q(
        "INSERT INTO configuracion (clave, valor) VALUES (%s,%s) ON CONFLICT (clave) DO UPDATE SET valor=EXCLUDED.valor",
        (clave, json.dumps(valor, ensure_ascii=False)),
    )


def verificar_usuario(usuario, clave):
    fila = q1("SELECT * FROM usuarios WHERE usuario=%s AND activo", (usuario.strip().lower(),))
    if fila and bcrypt.checkpw(clave.encode(), fila["password_hash"].encode()):
        return fila
    return None


def obtener_usuario(usuario):
    return q1("SELECT id, usuario, nombre, primer_nombre, segundo_nombre, primer_apellido, segundo_apellido, correo, rol, activo FROM usuarios WHERE usuario=%s", (usuario,))


def listar_usuarios():
    return q("SELECT id, usuario, nombre, primer_nombre, segundo_nombre, primer_apellido, segundo_apellido, correo, rol, activo FROM usuarios ORDER BY id")


def actualizar_perfil(usuario, pn, sn, pa, sa, correo):
    nom = nombre_corto(pn, pa)
    q(
        "UPDATE usuarios SET nombre=%s, primer_nombre=%s, segundo_nombre=%s, primer_apellido=%s, segundo_apellido=%s, correo=%s WHERE usuario=%s",
        (nom, pn.strip(), (sn or "").strip(), pa.strip(), (sa or "").strip(), correo.strip().lower(), usuario),
    )
    return obtener_usuario(usuario)


def cambiar_clave(usuario, clave_actual, clave_nueva):
    fila = q1("SELECT * FROM usuarios WHERE usuario=%s AND activo", (usuario,))
    if not fila or not bcrypt.checkpw(clave_actual.encode(), fila["password_hash"].encode()):
        return "La contraseña actual no es correcta."
    if len(clave_nueva) < 6:
        return "La nueva contraseña debe tener al menos 6 caracteres."
    h = bcrypt.hashpw(clave_nueva.encode(), bcrypt.gensalt()).decode()
    q("UPDATE usuarios SET password_hash=%s WHERE usuario=%s", (h, usuario))
    return None


def crear_usuario(usuario, pn, sn, pa, sa, correo, rol, clave):
    u_limpio = usuario.strip().lower()
    if q1("SELECT 1 FROM usuarios WHERE usuario=%s", (u_limpio,)):
        return "Ese nombre de usuario ya existe."
    if len(clave) < 6:
        return "La contraseña debe tener al menos 6 caracteres."
    if rol not in ("JUEZ", "SECRETARIA", "EQUIPO"):
        return "Rol inválido."
    nom = nombre_corto(pn, pa)
    h = bcrypt.hashpw(clave.encode(), bcrypt.gensalt()).decode()
    q(
        "INSERT INTO usuarios (usuario, nombre, primer_nombre, segundo_nombre, primer_apellido, segundo_apellido, correo, rol, password_hash) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (u_limpio, nom, pn.strip(), (sn or "").strip(), pa.strip(), (sa or "").strip(), correo.strip().lower(), rol, h),
    )
    return None
