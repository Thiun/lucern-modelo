"""Portal Único de Lucern (Prisma): punto de entrada único del juez y su despacho.

Arquitectura sin base de datos propia: opera exclusivamente sobre las APIs
de AppFlowy Cloud (REST) y OpenContracts 3.1.1 (GraphQL).
"""
import base64
import json
import os
import re
import threading
import time
from datetime import date

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape
from starlette.middleware.sessions import SessionMiddleware

from . import servicios as s
from .almacen import store
from .appflowy import AF_PUBLIC, AppFlowy
from .opencontracts import OC_API_PUBLIC, OC_PUBLIC, OpenContracts
from .validaciones import (ESTADOS, ESTADOS_OFICIO, MATERIAS, PROCEDIMIENTOS,
                           RESPONSABLES, TIPOS_ESCRITO, TIPOS_EVENTO,
                           dias_de_despacho)

BASE = os.path.dirname(__file__)
app = FastAPI(title="Portal Único Lucern")
app.mount("/static", StaticFiles(directory=os.path.join(BASE, "static")), name="static")
tpl = Jinja2Templates(directory=os.path.join(BASE, "templates"))
tpl.env.globals.update(AF_PUBLIC=AF_PUBLIC, OC_PUBLIC=OC_PUBLIC, hoy=date.today)
tpl.env.filters["dias"] = dias_de_despacho
tpl.env.filters["usd"] = lambda v: "" if v is None else f"USD {float(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
tpl.env.filters["fecha"] = lambda v: v.strftime("%d/%m/%Y") if hasattr(v, "strftime") else (v or "")
tpl.env.filters["fechahora"] = lambda v: v.astimezone().strftime("%d/%m/%Y %H:%M") if hasattr(v, "strftime") else (v or "")
def _render_md_juridico(texto):
    """Convierte Markdown básico de respuestas IA a HTML seguro y ajusta páginas base-0 a base-1."""
    if not texto:
        return Markup("")
    s_txt = str(texto).replace("\r\n", "\n")
    # Si el asistente devolvió páginas con índice 0 (p. ej. [p. 0]), convertir a numeración humana (pág. 1)
    tiene_cero = bool(re.search(r"[\[(]\s*p(?:ág)?\.?\s*0\b", s_txt, flags=re.I))
    if tiene_cero:
        s_txt = re.sub(
            r"([\[(]\s*)p(?:ág)?\.?\s*(\d+)(\s*[\])])",
            lambda m: f"{m.group(1)}pág. {int(m.group(2)) + 1}{m.group(3)}",
            s_txt,
            flags=re.I,
        )
    else:
        s_txt = re.sub(
            r"([\[(]\s*)p\.?\s*(\d+)(\s*[\])])",
            lambda m: f"{m.group(1)}pág. {m.group(2)}{m.group(3)}",
            s_txt,
            flags=re.I,
        )

    def _inline(linea):
        h = str(escape(linea))
        h = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", h)
        h = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*(?!\*)", r"<em>\1</em>", h)
        h = re.sub(r"`([^`]+)`", r"<code>\1</code>", h)
        return h

    out = []
    en_ul = False
    for raw in s_txt.split("\n"):
        linea = raw.strip()
        if not linea:
            if en_ul:
                out.append("</ul>")
                en_ul = False
            continue
        m_li = re.match(r"^(?:[-*•]|\d+\.)\s+(.+)$", linea)
        if m_li:
            if not en_ul:
                out.append("<ul>")
                en_ul = True
            out.append(f"<li>{_inline(m_li.group(1))}</li>")
            continue
        if en_ul:
            out.append("</ul>")
            en_ul = False
        if linea.startswith(">"):
            out.append(f'<blockquote class="cita-md">{_inline(linea.lstrip(">").strip())}</blockquote>')
        elif re.match(r"^#{1,4}\s+", linea):
            out.append(f'<p class="md-h"><strong>{_inline(re.sub(r"^#{1,4}\s+", "", linea))}</strong></p>')
        else:
            out.append(f"<p>{_inline(linea)}</p>")
    if en_ul:
        out.append("</ul>")
    return Markup("\n".join(out))


def _detalle_humano(det):
    """Convierte el diccionario de detalle de bitácora en texto legible (sin JSON ni rutas internas)."""
    if not isinstance(det, dict) or not det:
        return ""
    partes = []
    if det.get("documento"):
        partes.append(f"Documento: {det['documento']}")
    if det.get("tarea"):
        partes.append(f"Tarea: {det['tarea']}")
    if det.get("criterio"):
        partes.append(f"Criterio: {str(det['criterio'])[:110]}")
    if det.get("texto"):
        partes.append(str(det["texto"])[:110])
    if det.get("comentario"):
        partes.append(f"Comentario: {det['comentario']}")
    if det.get("nuevas") is not None:
        n = det["nuevas"]
        partes.append(f"{n} hallazgo(s) sincronizado(s)")
    if det.get("documentos") is not None and det.get("extract"):
        partes.append(f"Extracción sobre {det['documentos']} escrito(s)")
    if det.get("nuevo_usuario"):
        partes.append(f"Usuario: {det['nuevo_usuario']}")
    if det.get("correo"):
        partes.append(f"Correo: {det['correo']}")
    if det.get("despues") and isinstance(det["despues"], dict):
        cambios = [f"{k.replace('_', ' ')}: {v}" for k, v in det["despues"].items() if v and str(v) != "None"]
        if cambios:
            partes.append(", ".join(cambios[:3]))
    if det.get("errores") and isinstance(det["errores"], list):
        partes.append("; ".join(str(e) for e in det["errores"][:2]))
    if det.get("error"):
        partes.append(f"Error: {str(det['error'])[:120]}")
    return " · ".join(partes)


_ACCIONES_TECNICAS = (
    "Estructura de trabajo verificada",
    "Acceso a AppFlowy",
    "Acceso a OpenContracts",
    "Corpus del expediente creado",
    "Fila de la causa guardada",
    "Sincronización automática",
)


def _es_evento_tecnico(ev):
    acc = (ev.get("accion") or "").strip()
    return any(acc.startswith(p) for p in _ACCIONES_TECNICAS)


tpl.env.filters["json"] = lambda v: json.dumps(v, ensure_ascii=False, indent=1, default=str)
tpl.env.filters["md_juridico"] = _render_md_juridico
tpl.env.filters["detalle_humano"] = _detalle_humano


@app.on_event("startup")
def iniciar():
    def ciclo():
        if not store.listo():
            s.inicializar_al_arrancar()
        time.sleep(20)
        fallos = 0
        while True:
            try:
                if not store.listo():
                    s.aprovisionar("sistema")
                s.sincronizar()
                fallos = 0
            except Exception as e:  # noqa: BLE001
                fallos += 1
                if fallos == 3 and store.listo():
                    store.bitacora("Sincronización automática fallida", "Portal", "sincronizador",
                                   detalle={"error": str(e)}, resultado="ERROR")
            time.sleep(int(os.environ.get("SYNC_SEGUNDOS", "60")))

    threading.Thread(target=ciclo, daemon=True).start()


def asegurar_listo():
    if not store.listo():
        s.cfg()


# ----------------------------- utilidades -----------------------------
def usuario(req: Request):
    return req.session.get("u")


def render(req, nombre, **ctx):
    ctx.update(request=req, u=usuario(req), aviso=req.session.pop("aviso", None), errores=req.session.pop("errores", None))
    return tpl.TemplateResponse(req, nombre, ctx)


def volver(req, url, aviso=None, errores=None):
    if aviso:
        req.session["aviso"] = aviso
    if errores:
        req.session["errores"] = errores
    return RedirectResponse(url, status_code=303)


@app.middleware("http")
async def exigir_sesion(req: Request, call_next):
    libre = req.url.path.startswith(("/static", "/login", "/api/salud"))
    if not libre and not req.session.get("u"):
        return RedirectResponse("/login", status_code=303)
    return await call_next(req)


# Se agrega después para que envuelva al control de sesión (Starlette: el último agregado es el más externo)
app.add_middleware(SessionMiddleware, secret_key=os.environ.get("PORTAL_SECRET", "lucern"),
                   session_cookie="lucern_sesion", max_age=12 * 3600)


# ----------------------------- sesión (SSO) -----------------------------
@app.get("/login", response_class=HTMLResponse)
def login_form(req: Request):
    return render(req, "login.html")


@app.post("/login")
def login(req: Request, usuario_: str = Form(..., alias="usuario"), clave: str = Form(...)):
    try:
        asegurar_listo()
    except Exception as e:  # noqa: BLE001
        return volver(req, "/login", errores=[f"No se pudo conectar con AppFlowy / OpenContracts: {e}"])
    u = store.verificar_usuario(usuario_, clave)
    if not u:
        store.bitacora("Inicio de sesión fallido", "Portal", usuario_, detalle={}, resultado="RECHAZADO")
        return volver(req, "/login", errores=["Usuario o contraseña incorrectos."])
    req.session["u"] = {
        "usuario": u["usuario"],
        "nombre": u["nombre"],
        "primer_nombre": u.get("primer_nombre") or u["nombre"],
        "correo": u.get("correo") or "",
        "rol": u["rol"],
    }
    req.session["bienvenida"] = True
    estado = {}
    for nombre, fn in [("AppFlowy", lambda: s.af.sesion()), ("OpenContracts", lambda: s.oc.token())]:
        try:
            fn()
            estado[nombre] = "sesión obtenida"
        except Exception as e:  # noqa: BLE001
            estado[nombre] = f"sin conexión: {e}"
    store.bitacora("Inicio de sesión único", "Portal → AppFlowy + OpenContracts", u["usuario"], u["rol"], detalle=estado)
    return RedirectResponse("/", status_code=303)


@app.get("/salir")
def salir(req: Request):
    u = usuario(req)
    if u:
        store.bitacora("Cierre de sesión", "Portal", u["usuario"], u["rol"])
    req.session.clear()
    return RedirectResponse("/login", status_code=303)


@app.get("/sso/appflowy")
def sso_appflowy(req: Request, destino: str = ""):
    u = usuario(req)
    if not destino:
        k = s.cfg()
        destino = f"/app/{k['af_workspace_id']}/{k['af_causas_view']}"
    ses = s.af.sesion()
    datos = {k: ses[k] for k in ("access_token", "refresh_token", "expires_at", "expires_in", "token_type") if k in ses}
    datos["user"] = ses.get("user")
    frag = base64.urlsafe_b64encode(json.dumps({"token": datos, "destino": destino}).encode()).decode()
    store.bitacora("Acceso a AppFlowy con inicio de sesión único", "Portal → AppFlowy", u["usuario"], u["rol"], detalle={"destino": destino})
    return RedirectResponse(f"{AF_PUBLIC}/lucern-sso.html#{frag}", status_code=303)


@app.get("/sso/opencontracts")
def sso_opencontracts(req: Request, destino: str = "/corpuses"):
    u = usuario(req)
    frag = base64.urlsafe_b64encode(json.dumps({"token": s.oc.token(), "api": OC_API_PUBLIC, "destino": destino}).encode()).decode()
    store.bitacora("Acceso a OpenContracts con inicio de sesión único", "Portal → OpenContracts", u["usuario"], u["rol"], detalle={"destino": destino})
    return RedirectResponse(f"{OC_PUBLIC}/lucern-sso.html#{frag}", status_code=303)


# ----------------------------- inicio -----------------------------
@app.get("/", response_class=HTMLResponse)
def inicio(req: Request):
    asegurar_listo()
    u_ses = usuario(req)
    perfil = store.obtener_usuario(u_ses["usuario"]) if u_ses else None
    if perfil:
        req.session["u"] = {
            "usuario": perfil["usuario"],
            "nombre": perfil["nombre"],
            "primer_nombre": perfil.get("primer_nombre") or perfil["nombre"],
            "correo": perfil.get("correo") or "",
            "rol": perfil["rol"],
        }
    causas = s.listar_causas(ordenar_vencimiento=True)
    proximas = [c for c in causas if c["fecha_vencimiento"] and c["fecha_vencimiento"] >= date.today()][:6]
    pendientes = store.contar_hallazgos_pendientes()
    sync = store.ultima_sync
    ult = [e for e in store.listar_bitacora(limite=40) if not _es_evento_tecnico(e)][:8]
    bienvenida = req.session.pop("bienvenida", False)
    return render(req, "inicio.html", causas=causas, proximas=proximas, pendientes=pendientes, sync=sync, ultimos=ult,
                  bienvenida=bienvenida, perfil=perfil)


@app.get("/api/salud")
def salud():
    estado = {"portal": True}
    try:
        estado["appflowy"] = AppFlowy().salud()
    except Exception:  # noqa: BLE001
        estado["appflowy"] = False
    estado["opencontracts"] = OpenContracts().salud()
    return JSONResponse(estado)


@app.post("/sincronizar")
def sincronizar(req: Request):
    u = usuario(req)
    try:
        r = s.sincronizar(u["usuario"], u["rol"])
    except Exception as e:  # noqa: BLE001
        return volver(req, "/", errores=[f"No se pudo sincronizar: {e}"])
    msg = f"Sincronización completa: {r['actualizadas']} causa(s) leídas desde AppFlowy, {r['documentos_oc']} documento(s) en OpenContracts."
    errores = []
    if r["nuevas_en_appflowy"]:
        errores.append("Causas cargadas directamente en AppFlowy sin corpus en OpenContracts: " + ", ".join(r["nuevas_en_appflowy"]))
    if r["duplicados"]:
        errores.append("Expedientes duplicados en AppFlowy: " + ", ".join(r["duplicados"]))
    if r["invalidas"]:
        errores.append("Filas de AppFlowy con número de expediente inválido: " + ", ".join(r["invalidas"]))
    return volver(req, req.headers.get("referer", "/"), aviso=msg, errores=errores or None)


@app.post("/admin/aprovisionar")
def aprovisionar(req: Request):
    u = usuario(req)
    if u["rol"] != "JUEZ":
        return volver(req, "/", errores=["Solo el juez puede reconfigurar las aplicaciones."])
    try:
        s.aprovisionar(u["usuario"])
    except Exception as e:  # noqa: BLE001
        return volver(req, "/", errores=[f"Error al configurar: {e}"])
    return volver(req, "/", aviso="Estructura de trabajo verificada en AppFlowy y OpenContracts.")


@app.post("/admin/normativa")
async def normativa(req: Request, titulo: str = Form(...), archivo: UploadFile = File(...)):
    u = usuario(req)
    if u["rol"] != "JUEZ":
        return volver(req, "/integracion", errores=["Solo el juez puede cargar normativa de consulta."])
    s.subir_normativa(titulo, archivo.filename, await archivo.read(), u["usuario"])
    return volver(req, "/integracion", aviso=f"«{titulo}» cargado en el corpus «Jurisprudencia y normativas».")


# ----------------------------- causas -----------------------------
@app.get("/causas", response_class=HTMLResponse)
def causas(req: Request, estado: str = "", responsable: str = ""):
    asegurar_listo()
    filas = s.listar_causas(estado=estado, responsable=responsable)
    paq = s.cargar_causas()
    return render(req, "causas.html", causas=filas, ESTADOS=ESTADOS, RESPONSABLES=RESPONSABLES,
                  f_estado=estado, f_resp=responsable, pendientes_af=paq["nuevas_en_appflowy"])


@app.get("/causas/nueva", response_class=HTMLResponse)
def nueva(req: Request):
    return render(req, "nueva.html", d=req.session.pop("form", {}), MATERIAS=MATERIAS, PROCEDIMIENTOS=PROCEDIMIENTOS,
                  RESPONSABLES=RESPONSABLES, ESTADOS=ESTADOS, TIPOS_EVENTO=TIPOS_EVENTO, ESTADOS_OFICIO=ESTADOS_OFICIO)


@app.post("/causas")
async def crear(req: Request):
    u = usuario(req)
    if u["rol"] == "EQUIPO":
        return volver(req, "/causas", errores=["El registro de causas corresponde a la Secretaría o al Juez."])
    form = dict(await req.form())
    causa, errores = s.registrar_causa(dict(form), u["usuario"], u["rol"])
    if errores:
        req.session["form"] = {k: v for k, v in form.items()}
        return volver(req, "/causas/nueva", errores=errores)
    return volver(req, f"/causas/{causa['id']}", aviso=f"Causa {causa['numero_expediente']} registrada correctamente.")


@app.post("/causas/incorporar")
def incorporar(req: Request, expediente: str = Form(...)):
    u = usuario(req)
    causa, errores = s.incorporar_desde_appflowy(expediente.strip().upper(), u["usuario"], u["rol"])
    if errores:
        return volver(req, "/causas", errores=errores)
    return volver(req, f"/causas/{causa['id']}", aviso=f"Causa {expediente} validada y vinculada con OpenContracts.")


@app.get("/causas/{cid}", response_class=HTMLResponse)
def detalle(req: Request, cid: str):
    asegurar_listo()
    c = s.obtener_causa(cid)
    if not c:
        return volver(req, "/causas", errores=["La causa no existe."])
    k = s.cfg()
    return render(
        req, "causa.html", c=c, k=k,
        docs=s.listar_documentos(c),
        borradores=s.listar_borradores(c),
        tareas=s.listar_tareas(c),
        hallazgos=store.listar_hallazgos(c["numero_expediente"]),
        bit=[e for e in store.listar_bitacora(causa=c["numero_expediente"], limite=40) if not _es_evento_tecnico(e)][:25],
        ESTADOS=ESTADOS, RESPONSABLES=RESPONSABLES, TIPOS=TIPOS_ESCRITO, TIPOS_EVENTO=TIPOS_EVENTO,
        ESTADOS_OFICIO=ESTADOS_OFICIO, MODELOS=list(k["af_modelos"].keys()),
        url_af=AppFlowy.url_vista(c["af_workspace_id"], k["af_causas_view"], c["af_row_id"]) if c.get("af_row_id") else None,
        url_oc_path=f"/c/{c['oc_creator_slug']}/{c['oc_corpus_slug']}" if c.get("oc_corpus_slug") else None,
    )


@app.post("/causas/{cid}/estado")
async def estado(req: Request, cid: str):
    u = usuario(req)
    f = dict(await req.form())
    errores = s.actualizar_causa(
        cid,
        {"estado_procesal": f.get("estado_procesal"), "fecha_vencimiento": f.get("fecha_vencimiento") or None,
         "tipo_evento": f.get("tipo_evento") or None, "responsable": f.get("responsable"),
         "estado_oficio": f.get("estado_oficio")},
        u["usuario"], u["rol"],
    )
    return volver(req, f"/causas/{cid}", aviso=None if errores else "Estado y vencimiento actualizados correctamente.", errores=errores or None)


@app.post("/causas/{cid}/documentos")
async def documentos(req: Request, cid: str, tipo: str = Form(...), titulo: str = Form(...), archivo: UploadFile = File(...)):
    u = usuario(req)
    errores = s.subir_escrito(cid, tipo, titulo, archivo.filename, await archivo.read(), u["usuario"], u["rol"])
    return volver(req, f"/causas/{cid}", aviso=None if errores else f"«{titulo}» cargado e indexado como {tipo}.",
                  errores=errores or None)


@app.post("/causas/{cid}/borrador")
def borrador(req: Request, cid: str, modelo: str = Form(...)):
    u = usuario(req)
    vid, errores = s.generar_borrador(cid, modelo, u["usuario"], u["rol"])
    return volver(req, f"/causas/{cid}", aviso=None if errores else f"Borrador creado a partir de «{modelo}».",
                  errores=errores or None)


@app.post("/causas/{cid}/tareas")
def tarea(req: Request, cid: str, titulo: str = Form(...), responsable: str = Form(...),
          directrices: str = Form(""), fecha_limite: str = Form("")):
    u = usuario(req)
    errores = s.asignar_tarea(cid, titulo, responsable, directrices, fecha_limite or None, u["usuario"], u["rol"])
    return volver(req, f"/causas/{cid}", aviso=None if errores else "Tarea publicada en el tablero del despacho.",
                  errores=errores or None)


@app.api_route("/causas/{cid}/extraccion", methods=["GET", "POST"])
def extraccion(req: Request, cid: str):
    u = usuario(req)
    if u["rol"] != "JUEZ":
        return volver(req, f"/causas/{cid}", errores=["Solo el juez puede preparar la extracción de datos clave."])
    try:
        ex_id, errores = s.preparar_extraccion(cid, u["usuario"], u["rol"])
    except Exception as e:  # noqa: BLE001
        return volver(req, f"/causas/{cid}", errores=[f"No se pudo preparar la extracción en OpenContracts: {e}"])
    if errores:
        return volver(req, f"/causas/{cid}", errores=errores)
    return RedirectResponse(f"/sso/opencontracts?destino=/extracts/{ex_id}", status_code=303)


@app.post("/causas/{cid}/hallazgos/importar")
def importar(req: Request, cid: str):
    u = usuario(req)
    try:
        n = s.importar_hallazgos(cid, u["usuario"], u["rol"])
    except Exception as e:  # noqa: BLE001
        return volver(req, f"/causas/{cid}", errores=[f"No se pudo leer OpenContracts: {e}"])
    return volver(req, f"/causas/{cid}#hallazgos", aviso=f"{n} respuesta(s) nuevas del asistente de IA para revisión del juez.")


@app.post("/causas/{cid}/hallazgos/manual")
def manual(req: Request, cid: str, texto: str = Form(...), fuente: str = Form("")):
    u = usuario(req)
    s.registrar_hallazgo_manual(cid, texto, fuente, u["usuario"], u["rol"])
    return volver(req, f"/causas/{cid}#hallazgos", aviso="Hallazgo registrado para decisión del juez.")


@app.post("/hallazgos/{hid}/decision")
def decision(req: Request, hid: str, decision: str = Form(...), comentario: str = Form("")):
    u = usuario(req)
    h = store.obtener_hallazgo(hid)
    if not h:
        return volver(req, "/causas", errores=["El hallazgo indicado no existe."])
    errores = s.decidir_hallazgo(hid, decision, comentario, u["usuario"], u["rol"])
    return volver(req, f"/causas/{h['causa_id']}#hallazgos",
                  aviso=None if errores else f"Decisión registrada ({decision.lower()}) en la bitácora del expediente.",
                  errores=errores or None)


@app.post("/causas/{cid}/cerrar")
def cerrar(req: Request, cid: str, criterio: str = Form("")):
    u = usuario(req)
    if u["rol"] != "JUEZ":
        return volver(req, f"/causas/{cid}", errores=["Solo el juez puede cerrar la causa."])
    errores = s.cerrar_causa(cid, criterio, u["usuario"], u["rol"])
    return volver(req, f"/causas/{cid}", aviso=None if errores else "Causa cerrada: sentencia publicada y criterio jurídico resguardado.",
                  errores=errores or None)


# ----------------------------- auditoría e integración -----------------------------
@app.get("/bitacora", response_class=HTMLResponse)
def bitacora(req: Request, causa: str = "", tecnico: int = 0):
    asegurar_listo()
    filas = store.listar_bitacora(causa=causa or None, limite=300)
    if not tecnico:
        filas = [e for e in filas if not _es_evento_tecnico(e)]
    return render(req, "bitacora.html", filas=filas, causa=causa, tecnico=bool(tecnico))


@app.get("/integracion", response_class=HTMLResponse)
def integracion(req: Request):
    asegurar_listo()
    mapeo = s.listar_causas()
    return render(req, "integracion.html", mapeo=mapeo, k=s.cfg(), sync=store.ultima_sync)


# ----------------------------- configuración y usuarios -----------------------------
@app.get("/configuracion", response_class=HTMLResponse)
def configuracion(req: Request):
    asegurar_listo()
    u = usuario(req)
    perfil = store.obtener_usuario(u["usuario"])
    usuarios_lista = store.listar_usuarios() if u["rol"] == "JUEZ" else []
    return render(req, "configuracion.html", perfil=perfil, usuarios_lista=usuarios_lista)


@app.post("/configuracion/perfil")
def configuracion_perfil(
    req: Request,
    primer_nombre: str = Form(...),
    segundo_nombre: str = Form(""),
    primer_apellido: str = Form(...),
    segundo_apellido: str = Form(""),
    correo: str = Form(...),
):
    asegurar_listo()
    u = usuario(req)
    errores = []
    if not primer_nombre.strip():
        errores.append("El primer nombre es obligatorio.")
    if not primer_apellido.strip():
        errores.append("El primer apellido es obligatorio.")
    if "@" not in correo or "." not in correo.split("@")[-1]:
        errores.append("Ingrese un correo electrónico válido.")
    if errores:
        return volver(req, "/configuracion", errores=errores)
    act = store.actualizar_perfil(u["usuario"], primer_nombre, segundo_nombre, primer_apellido, segundo_apellido, correo)
    req.session["u"] = {
        "usuario": act["usuario"],
        "nombre": act["nombre"],
        "primer_nombre": act["primer_nombre"],
        "correo": act["correo"],
        "rol": act["rol"],
    }
    store.bitacora("Actualización de perfil de usuario", "Portal → AppFlowy", u["usuario"], u["rol"], detalle={"correo": act["correo"]})
    return volver(req, "/configuracion", aviso="Datos personales actualizados en AppFlowy correctamente.")


@app.post("/configuracion/clave")
def configuracion_clave(
    req: Request,
    clave_actual: str = Form(...),
    clave_nueva: str = Form(...),
    clave_confirmar: str = Form(...),
):
    asegurar_listo()
    u = usuario(req)
    if clave_nueva != clave_confirmar:
        return volver(req, "/configuracion", errores=["La nueva contraseña y su confirmación no coinciden."])
    err = store.cambiar_clave(u["usuario"], clave_actual, clave_nueva)
    if err:
        return volver(req, "/configuracion", errores=[err])
    store.bitacora("Cambio de contraseña", "Portal → AppFlowy", u["usuario"], u["rol"])
    return volver(req, "/configuracion", aviso="Contraseña actualizada correctamente.")


@app.post("/configuracion/usuarios")
def configuracion_crear_usuario(
    req: Request,
    nuevo_usuario: str = Form(...),
    primer_nombre: str = Form(...),
    segundo_nombre: str = Form(""),
    primer_apellido: str = Form(...),
    segundo_apellido: str = Form(""),
    correo: str = Form(...),
    rol: str = Form(...),
    clave: str = Form(...),
):
    asegurar_listo()
    u = usuario(req)
    if u["rol"] != "JUEZ":
        return volver(req, "/configuracion", errores=["Solo el juez puede crear nuevos usuarios del despacho."])
    if not nuevo_usuario.strip() or not primer_nombre.strip() or not primer_apellido.strip() or "@" not in correo:
        return volver(req, "/configuracion", errores=["Complete todos los campos obligatorios con datos válidos."])
    err = store.crear_usuario(nuevo_usuario, primer_nombre, segundo_nombre, primer_apellido, segundo_apellido, correo, rol, clave)
    if err:
        return volver(req, "/configuracion", errores=[err])
    store.bitacora("Registro de usuario del despacho", "Portal → AppFlowy", u["usuario"], u["rol"],
                   detalle={"nuevo_usuario": nuevo_usuario.strip().lower(), "rol": rol})
    return volver(req, "/configuracion", aviso=f"Usuario «{nuevo_usuario.strip().lower()}» creado correctamente.")
