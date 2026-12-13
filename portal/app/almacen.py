"""Almacén sin base de datos propia para el Portal Único Lucern.

Toda la persistencia reside exclusivamente en las bases de datos nativas de
AppFlowy Cloud (vía API REST) y OpenContracts (vía API GraphQL).
El portal mantiene únicamente una caché en memoria de corta duración para
acelerar las lecturas repetidas y una cola en segundo plano para la bitácora.
"""
import json
import queue
import threading
import time
import uuid
from datetime import date, datetime, timezone

import bcrypt

USUARIOS_INICIALES = [
    ("juez", "Lúcia", "Elena", "Cardoso", "Mendoza", "luciacardoso@jueza.com", "JUEZ", "lucern2026", 1),
    ("secretaria", "Carmen", "Teresa", "Salazar", "Rojas", "carmensalazar@secretaria.com", "SECRETARIA", "lucern2026", 2),
    ("asistente", "Andrés", "José", "Paredes", "Vega", "andresparedes@asistente.com", "EQUIPO", "lucern2026", 3),
]

CAMPOS_USUARIOS = [
    ("Primer nombre", 0, None),
    ("Segundo nombre", 0, None),
    ("Primer apellido", 0, None),
    ("Segundo apellido", 0, None),
    ("Correo", 0, None),
    ("Rol", 0, None),
    ("Password hash", 0, None),
    ("Activo", 0, None),
    ("Orden", 0, None),
]

CAMPOS_HALLAZGOS = [
    ("Expediente", 0, None),
    ("OC Message ID", 0, None),
    ("OC Conversation ID", 0, None),
    ("Pregunta", 0, None),
    ("Respuesta", 0, None),
    ("Fuentes JSON", 0, None),
    ("Decisión", 0, None),
    ("Comentario", 0, None),
    ("Decidido por", 0, None),
    ("Decidido en", 0, None),
    ("OC Thread ID", 0, None),
    ("Importado en", 0, None),
]

CAMPOS_BITACORA = [
    ("Fecha", 0, None),
    ("Usuario", 0, None),
    ("Rol", 0, None),
    ("Acción", 0, None),
    ("Sistema", 0, None),
    ("Causa", 0, None),
    ("Detalle JSON", 0, None),
    ("Resultado", 0, None),
]


def nombre_corto(pn, pa):
    return " ".join(p for p in ((pn or "").strip(), (pa or "").strip()) if p)


def nombre_completo(u):
    partes = [u.get("primer_nombre"), u.get("segundo_nombre"), u.get("primer_apellido"), u.get("segundo_apellido")]
    res = " ".join(p.strip() for p in partes if p and p.strip())
    return res or u.get("nombre") or u.get("usuario") or ""


def parse_fecha(v):
    if isinstance(v, date) and not isinstance(v, datetime):
        return v
    if isinstance(v, dict):
        v = v.get("pretty_start_date") or v.get("start")
    if not v:
        return None
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def parse_fechahora(v):
    if isinstance(v, datetime):
        return v
    if not v:
        return None
    try:
        dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


class AlmacenAPI:
    """Gestiona usuarios, hallazgos, bitácora y caché en memoria usando AppFlowy API."""

    def __init__(self):
        self._lock = threading.RLock()
        self._af = None
        self._ws = None
        self._db_usuarios = None
        self._db_hallazgos = None
        self._db_bitacora = None
        self._prim_usuarios = None
        self._prim_hallazgos = None
        self._prim_bitacora = None
        self._listo = False

        # Cachés en memoria (respaldados en AppFlowy)
        self._usuarios: dict[str, dict] = {}
        self._hallazgos: dict[str, dict] = {}
        self._bitacora: list[dict] = []
        self._ultima_sync: dict | None = None
        self._ttl_cache: dict[str, tuple[float, object]] = {}

        # Cola asíncrona para persistir la bitácora en AppFlowy sin bloquear la UI
        self._cola_bit: queue.Queue = queue.Queue()
        self._hilo_bit = threading.Thread(target=self._worker_bitacora, daemon=True)
        self._hilo_bit.start()

    # ---------------- caché TTL ----------------
    def cache_get(self, clave, ttl=25.0):
        with self._lock:
            item = self._ttl_cache.get(clave)
            if item and (time.time() - item[0]) < ttl:
                return item[1]
        return None

    def cache_set(self, clave, valor):
        with self._lock:
            self._ttl_cache[clave] = (time.time(), valor)
        return valor

    def cache_invalidar(self, *claves):
        with self._lock:
            if not claves:
                self._ttl_cache.clear()
            else:
                for k in claves:
                    self._ttl_cache.pop(k, None)

    @property
    def ultima_sync(self):
        return self._ultima_sync

    @ultima_sync.setter
    def ultima_sync(self, v):
        self._ultima_sync = v

    # ---------------- inicialización sobre AppFlowy ----------------
    def configurar(self, af, ws, db_usuarios, db_hallazgos, db_bitacora):
        with self._lock:
            self._af = af
            self._ws = ws
            self._db_usuarios = db_usuarios
            self._db_hallazgos = db_hallazgos
            self._db_bitacora = db_bitacora
            self._prim_usuarios = self._campo_primario(db_usuarios)
            self._prim_hallazgos = self._campo_primario(db_hallazgos)
            self._prim_bitacora = self._campo_primario(db_bitacora)
            self._cargar_usuarios()
            self._asegurar_usuarios_iniciales()
            self._cargar_hallazgos()
            self._cargar_bitacora()
            self._listo = True

    def listo(self):
        return self._listo

    def _campo_primario(self, dbid):
        return next(f["name"] for f in self._af.campos(self._ws, dbid) if f["is_primary"])

    # ---------------- usuarios ----------------
    def _cargar_usuarios(self):
        filas = self._af.filas(self._ws, self._db_usuarios)
        res = {}
        for f in filas:
            c = f.get("cells") or {}
            u = (c.get(self._prim_usuarios) or "").strip().lower()
            if not u:
                continue
            pn = (c.get("Primer nombre") or "").strip()
            sn = (c.get("Segundo nombre") or "").strip()
            pa = (c.get("Primer apellido") or "").strip()
            sa = (c.get("Segundo apellido") or "").strip()
            correo = (c.get("Correo") or "").strip().lower()
            rol = (c.get("Rol") or "EQUIPO").strip().upper()
            ph = (c.get("Password hash") or "").strip()
            activo = str(c.get("Activo") or "true").strip().lower() != "false"
            try:
                orden = int(c.get("Orden") or 99)
            except ValueError:
                orden = 99
            res[u] = {
                "id": orden,
                "usuario": u,
                "nombre": nombre_corto(pn, pa) or u,
                "primer_nombre": pn,
                "segundo_nombre": sn,
                "primer_apellido": pa,
                "segundo_apellido": sa,
                "correo": correo,
                "rol": rol,
                "password_hash": ph,
                "activo": activo,
            }
        self._usuarios = res

    def _guardar_usuario_af(self, udict):
        celdas = {
            self._prim_usuarios: udict["usuario"],
            "Primer nombre": udict["primer_nombre"],
            "Segundo nombre": udict["segundo_nombre"],
            "Primer apellido": udict["primer_apellido"],
            "Segundo apellido": udict["segundo_apellido"],
            "Correo": udict["correo"],
            "Rol": udict["rol"],
            "Password hash": udict["password_hash"],
            "Activo": "true" if udict.get("activo", True) else "false",
            "Orden": str(udict.get("id", 99)),
        }
        self._af.upsert_fila(self._ws, self._db_usuarios, f"usr|{udict['usuario']}", celdas)

    def _asegurar_usuarios_iniciales(self):
        for usuario, pn, sn, pa, sa, correo, rol, clave, orden in USUARIOS_INICIALES:
            if usuario not in self._usuarios:
                h = bcrypt.hashpw(clave.encode(), bcrypt.gensalt()).decode()
                udict = {
                    "id": orden,
                    "usuario": usuario,
                    "nombre": nombre_corto(pn, pa),
                    "primer_nombre": pn,
                    "segundo_nombre": sn,
                    "primer_apellido": pa,
                    "segundo_apellido": sa,
                    "correo": correo,
                    "rol": rol,
                    "password_hash": h,
                    "activo": True,
                }
                self._guardar_usuario_af(udict)
                self._usuarios[usuario] = udict

    def _sin_hash(self, u):
        if not u:
            return None
        return {k: v for k, v in u.items() if k != "password_hash"}

    def verificar_usuario(self, usuario, clave):
        u_limpio = (usuario or "").strip().lower()
        with self._lock:
            fila = self._usuarios.get(u_limpio)
        if fila and fila.get("activo", True) and fila.get("password_hash"):
            try:
                if bcrypt.checkpw(clave.encode(), fila["password_hash"].encode()):
                    return self._sin_hash(fila)
            except ValueError:
                return None
        return None

    def obtener_usuario(self, usuario):
        with self._lock:
            return self._sin_hash(self._usuarios.get((usuario or "").strip().lower()))

    def listar_usuarios(self):
        with self._lock:
            lista = sorted(self._usuarios.values(), key=lambda x: (x.get("id", 99), x["usuario"]))
            return [self._sin_hash(u) for u in lista]

    def actualizar_perfil(self, usuario, pn, sn, pa, sa, correo):
        u_limpio = (usuario or "").strip().lower()
        with self._lock:
            u = self._usuarios.get(u_limpio)
            if not u:
                return None
            u = dict(u)
            u["primer_nombre"] = pn.strip()
            u["segundo_nombre"] = (sn or "").strip()
            u["primer_apellido"] = pa.strip()
            u["segundo_apellido"] = (sa or "").strip()
            u["correo"] = correo.strip().lower()
            u["nombre"] = nombre_corto(u["primer_nombre"], u["primer_apellido"])
            self._guardar_usuario_af(u)
            self._usuarios[u_limpio] = u
            return self._sin_hash(u)

    def cambiar_clave(self, usuario, clave_actual, clave_nueva):
        u_limpio = (usuario or "").strip().lower()
        with self._lock:
            fila = self._usuarios.get(u_limpio)
            if not fila or not fila.get("activo", True):
                return "La contraseña actual no es correcta."
            if not bcrypt.checkpw(clave_actual.encode(), fila["password_hash"].encode()):
                return "La contraseña actual no es correcta."
            if len(clave_nueva) < 6:
                return "La nueva contraseña debe tener al menos 6 caracteres."
            u = dict(fila)
            u["password_hash"] = bcrypt.hashpw(clave_nueva.encode(), bcrypt.gensalt()).decode()
            self._guardar_usuario_af(u)
            self._usuarios[u_limpio] = u
        return None

    def crear_usuario(self, usuario, pn, sn, pa, sa, correo, rol, clave):
        u_limpio = (usuario or "").strip().lower()
        with self._lock:
            if u_limpio in self._usuarios:
                return "Ese nombre de usuario ya existe."
            if len(clave) < 6:
                return "La contraseña debe tener al menos 6 caracteres."
            if rol not in ("JUEZ", "SECRETARIA", "EQUIPO"):
                return "Rol inválido."
            orden = max((x.get("id", 0) for x in self._usuarios.values()), default=0) + 1
            u = {
                "id": orden,
                "usuario": u_limpio,
                "nombre": nombre_corto(pn, pa),
                "primer_nombre": pn.strip(),
                "segundo_nombre": (sn or "").strip(),
                "primer_apellido": pa.strip(),
                "segundo_apellido": (sa or "").strip(),
                "correo": correo.strip().lower(),
                "rol": rol,
                "password_hash": bcrypt.hashpw(clave.encode(), bcrypt.gensalt()).decode(),
                "activo": True,
            }
            self._guardar_usuario_af(u)
            self._usuarios[u_limpio] = u
        return None

    # ---------------- hallazgos de IA ----------------
    def _cargar_hallazgos(self):
        filas = self._af.filas(self._ws, self._db_hallazgos)
        res = {}
        for f in filas:
            c = f.get("cells") or {}
            hid = (c.get(self._prim_hallazgos) or "").strip()
            if not hid:
                continue
            try:
                fuentes = json.loads(c.get("Fuentes JSON") or "[]")
            except ValueError:
                fuentes = []
            res[hid] = {
                "id": hid,
                "causa_id": (c.get("Expediente") or "").strip().upper(),
                "numero_expediente": (c.get("Expediente") or "").strip().upper(),
                "oc_message_id": (c.get("OC Message ID") or "").strip() or None,
                "oc_conversation_id": (c.get("OC Conversation ID") or "").strip() or None,
                "pregunta": c.get("Pregunta") or "",
                "respuesta": c.get("Respuesta") or "",
                "fuentes": fuentes,
                "decision": (c.get("Decisión") or "PENDIENTE").strip().upper(),
                "comentario": c.get("Comentario") or "",
                "decidido_por": c.get("Decidido por") or None,
                "decidido_en": parse_fechahora(c.get("Decidido en")),
                "oc_thread_id": (c.get("OC Thread ID") or "").strip() or None,
                "importado_en": parse_fechahora(c.get("Importado en")) or datetime.now(timezone.utc),
            }
        self._hallazgos = res

    def _guardar_hallazgo_af(self, h):
        celdas = {
            self._prim_hallazgos: h["id"],
            "Expediente": h["causa_id"],
            "OC Message ID": h.get("oc_message_id") or "",
            "OC Conversation ID": h.get("oc_conversation_id") or "",
            "Pregunta": (h.get("pregunta") or "")[:1000],
            "Respuesta": (h.get("respuesta") or "")[:4000],
            "Fuentes JSON": json.dumps(h.get("fuentes") or [], ensure_ascii=False),
            "Decisión": h.get("decision") or "PENDIENTE",
            "Comentario": (h.get("comentario") or "")[:1000],
            "Decidido por": h.get("decidido_por") or "",
            "Decidido en": h["decidido_en"].isoformat() if isinstance(h.get("decidido_en"), datetime) else (h.get("decidido_en") or ""),
            "OC Thread ID": h.get("oc_thread_id") or "",
            "Importado en": h["importado_en"].isoformat() if isinstance(h.get("importado_en"), datetime) else (h.get("importado_en") or ""),
        }
        self._af.upsert_fila(self._ws, self._db_hallazgos, f"hal|{h['id']}", celdas)

    def listar_hallazgos(self, causa_id=None):
        with self._lock:
            vals = list(self._hallazgos.values())
        if causa_id:
            cid = causa_id.strip().upper()
            vals = [h for h in vals if h["causa_id"] == cid]
        vals.sort(key=lambda h: h.get("importado_en") or datetime.min.replace(tzinfo=timezone.utc))
        return vals

    def obtener_hallazgo(self, hid):
        with self._lock:
            return self._hallazgos.get(hid)

    def contar_hallazgos_pendientes(self):
        with self._lock:
            return sum(1 for h in self._hallazgos.values() if h.get("decision") == "PENDIENTE")

    def agregar_hallazgo(self, causa_id, pregunta, respuesta, fuentes, oc_message_id=None, oc_conversation_id=None):
        with self._lock:
            if oc_message_id:
                for existente in self._hallazgos.values():
                    if existente.get("oc_message_id") == oc_message_id:
                        return None
                hid = f"oc-{uuid.uuid5(uuid.NAMESPACE_OID, oc_message_id).hex[:12]}"
            else:
                hid = f"man-{uuid.uuid4().hex[:12]}"
            h = {
                "id": hid,
                "causa_id": causa_id.strip().upper(),
                "numero_expediente": causa_id.strip().upper(),
                "oc_message_id": oc_message_id,
                "oc_conversation_id": oc_conversation_id,
                "pregunta": pregunta or "",
                "respuesta": respuesta or "",
                "fuentes": fuentes or [],
                "decision": "PENDIENTE",
                "comentario": "",
                "decidido_por": None,
                "decidido_en": None,
                "oc_thread_id": None,
                "importado_en": datetime.now(timezone.utc),
            }
            self._guardar_hallazgo_af(h)
            self._hallazgos[hid] = h
            return h

    def actualizar_hallazgo(self, hid, decision, comentario, decidido_por, oc_thread_id=None):
        with self._lock:
            h = self._hallazgos.get(hid)
            if not h:
                return None
            h = dict(h)
            h["decision"] = decision
            h["comentario"] = comentario or ""
            h["decidido_por"] = decidido_por
            h["decidido_en"] = datetime.now(timezone.utc)
            if oc_thread_id:
                h["oc_thread_id"] = oc_thread_id
            self._guardar_hallazgo_af(h)
            self._hallazgos[hid] = h
            return h

    # ---------------- bitácora de auditoría ----------------
    def _cargar_bitacora(self):
        filas = self._af.filas(self._ws, self._db_bitacora)
        eventos = []
        for f in filas:
            c = f.get("cells") or {}
            eid = (c.get(self._prim_bitacora) or "").strip()
            if not eid:
                continue
            try:
                det = json.loads(c.get("Detalle JSON") or "{}")
            except ValueError:
                det = {}
            eventos.append({
                "id": eid,
                "fecha": parse_fechahora(c.get("Fecha")) or datetime.now(timezone.utc),
                "usuario": c.get("Usuario") or None,
                "rol": c.get("Rol") or None,
                "accion": c.get("Acción") or "",
                "sistema": c.get("Sistema") or "",
                "causa": (c.get("Causa") or "").strip() or None,
                "detalle": det,
                "resultado": c.get("Resultado") or "OK",
            })
        eventos.sort(key=lambda e: e["fecha"], reverse=True)
        self._bitacora = eventos[:500]

    def _worker_bitacora(self):
        while True:
            ev = self._cola_bit.get()
            try:
                if self._af and self._ws and self._db_bitacora and self._prim_bitacora:
                    celdas = {
                        self._prim_bitacora: ev["id"],
                        "Fecha": ev["fecha"].isoformat(),
                        "Usuario": ev.get("usuario") or "",
                        "Rol": ev.get("rol") or "",
                        "Acción": ev["accion"][:300],
                        "Sistema": ev["sistema"][:120],
                        "Causa": ev.get("causa") or "",
                        "Detalle JSON": json.dumps(ev.get("detalle") or {}, ensure_ascii=False, default=str)[:2000],
                        "Resultado": ev.get("resultado") or "OK",
                    }
                    self._af.upsert_fila(self._ws, self._db_bitacora, f"bit|{ev['id']}", celdas)
            except Exception:  # noqa: BLE001
                pass
            finally:
                self._cola_bit.task_done()

    def bitacora(self, accion, sistema, usuario=None, rol=None, causa=None, detalle=None, resultado="OK"):
        ahora = datetime.now(timezone.utc)
        ev = {
            "id": f"{ahora.strftime('%Y%m%dT%H%M%S%f')}-{uuid.uuid4().hex[:6]}",
            "fecha": ahora,
            "usuario": usuario,
            "rol": rol,
            "accion": accion,
            "sistema": sistema,
            "causa": causa,
            "detalle": detalle or {},
            "resultado": resultado,
        }
        with self._lock:
            self._bitacora.insert(0, ev)
            if len(self._bitacora) > 500:
                self._bitacora = self._bitacora[:500]
        self._cola_bit.put(ev)
        return ev

    def listar_bitacora(self, causa=None, limite=300):
        with self._lock:
            if causa:
                c = causa.strip().upper()
                return [e for e in self._bitacora if (e.get("causa") or "").upper() == c][:limite]
            return list(self._bitacora[:limite])


store = AlmacenAPI()
