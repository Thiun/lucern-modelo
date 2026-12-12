"""Portal Unico de Lucern (Prisma): punto de entrada unico del juez y su despacho."""
import base64
import json
import os
import threading
import time
from datetime import date

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from . import db, servicios as s
from .appflowy import AF_PUBLIC, AppFlowy
from .opencontracts import OC_API_PUBLIC, OC_PUBLIC, OpenContracts
from .validaciones import (ESTADOS, ESTADOS_OFICIO, MATERIAS, PROCEDIMIENTOS, RESPONSABLES, TIPOS_ESCRITO, TIPOS_EVENTO,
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
tpl.env.filters["json"] = lambda v: json.dumps(v, ensure_ascii=False, indent=1, default=str)


@app.on_event("startup")
def iniciar():
    db.inicializar()

    def ciclo():
        time.sleep(20)
        fallos = 0
        while True:
            try:
                if db.config_get("integracion"):
                    s.sincronizar()
                fallos = 0
            except Exception as e:  # noqa: BLE001
                fallos += 1
                # al encender, AppFlowy y OpenContracts tardan en responder: solo se registra si falla 3 veces seguidas
                if fallos == 3:
                    db.bitacora("Sincronización automática fallida", "Portal", "sincronizador", detalle={"error": str(e)}, resultado="ERROR")
            time.sleep(int(os.environ.get("SYNC_SEGUNDOS", "60")))

    threading.Thread(target=ciclo, daemon=True).start()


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


# Se agrega despues para que envuelva al control de sesion (Starlette: el ultimo agregado es el mas externo)
app.add_middleware(SessionMiddleware, secret_key=os.environ.get("PORTAL_SECRET", "lucern"), session_cookie="lucern_sesion",
                   max_age=12 * 3600)


# ----------------------------- sesion (SSO) -----------------------------
@app.get("/login", response_class=HTMLResponse)
def login_form(req: Request):
    return render(req, "login.html")


@app.post("/login")
def login(req: Request, usuario_: str = Form(..., alias="usuario"), clave: str = Form(...)):
    u = db.verificar_usuario(usuario_, clave)
    if not u:
        db.bitacora("Inicio de sesión fallido", "Portal", usuario_, detalle={}, resultado="RECHAZADO")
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
    db.bitacora("Inicio de sesión único", "Portal → AppFlowy + OpenContracts", u["usuario"], u["rol"], detalle=estado)
    return RedirectResponse("/", status_code=303)


@app.get("/salir")
def salir(req: Request):
    u = usuario(req)
    if u:
        db.bitacora("Cierre de sesión", "Portal", u["usuario"], u["rol"])
    req.session.clear()
    return RedirectResponse("/login", status_code=303)


@app.get("/sso/appflowy")
def sso_appflowy(req: Request, destino: str = ""):
    """Abre AppFlowy ya autenticado: entrega la sesion del despacho a la pagina puente de AppFlowy."""
    u = usuario(req)
    if not destino:
        k = s.cfg()
        destino = f"/app/{k['af_workspace_id']}/{k['af_causas_view']}"
    ses = s.af.sesion()
    datos = {k: ses[k] for k in ("access_token", "refresh_token", "expires_at", "expires_in", "token_type") if k in ses}
    datos["user"] = ses.get("user")
    frag = base64.urlsafe_b64encode(json.dumps({"token": datos, "destino": destino}).encode()).decode()
    db.bitacora("Acceso a AppFlowy con inicio de sesión único", "Portal → AppFlowy", u["usuario"], u["rol"], detalle={"destino": destino})
    return RedirectResponse(f"{AF_PUBLIC}/lucern-sso.html#{frag}", status_code=303)


@app.get("/sso/opencontracts")
def sso_opencontracts(req: Request, destino: str = "/corpuses"):
    u = usuario(req)
    frag = base64.urlsafe_b64encode(json.dumps({"token": s.oc.token(), "api": OC_API_PUBLIC, "destino": destino}).encode()).decode()
    db.bitacora("Acceso a OpenContracts con inicio de sesión único", "Portal → OpenContracts", u["usuario"], u["rol"], detalle={"destino": destino})
    return RedirectResponse(f"{OC_PUBLIC}/lucern-sso.html#{frag}", status_code=303)


# ----------------------------- inicio -----------------------------
@app.get("/", response_class=HTMLResponse)
def inicio(req: Request):
    u_ses = usuario(req)
    perfil = db.obtener_usuario(u_ses["usuario"]) if u_ses else None
    if perfil:
        req.session["u"] = {
            "usuario": perfil["usuario"],
            "nombre": perfil["nombre"],
            "primer_nombre": perfil.get("primer_nombre") or perfil["nombre"],
            "correo": perfil.get("correo") or "",
            "rol": perfil["rol"],
        }
    causas = db.q("SELECT c.*, m.estado_sync FROM causas c LEFT JOIN mapeo_ids m ON m.causa_id=c.id ORDER BY fecha_vencimiento NULLS LAST")
    proximas = [c for c in causas if c["fecha_vencimiento"] and c["fecha_vencimiento"] >= date.today()][:6]
    pendientes = db.q1("SELECT count(*) n FROM hallazgos WHERE decision='PENDIENTE'")["n"]
    sync = db.config_get("ultima_sync")
    ult = db.q("SELECT * FROM bitacora ORDER BY id DESC LIMIT 8")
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
    try:
        db.q("SELECT 1")
        estado["bd_puente"] = True
    except Exception:  # noqa: BLE001
        estado["bd_puente"] = False
    return JSONResponse(estado)


@app.post("/sincronizar")
def sincronizar(req: Request):
    u = usuario(req)
    try:
        r = s.sincronizar(u["usuario"], u["rol"])
    except Exception as e:  # noqa: BLE001
        return volver(req, "/", errores=[f"No se pudo sincronizar: {e}"])
    msg = f"Sincronización completa: {r['actualizadas']} causa(s) actualizadas desde AppFlowy, {r['documentos_oc']} documento(s) en OpenContracts."
    errores = []
    if r["nuevas_en_appflowy"]:
        errores.append("Causas cargadas directamente en AppFlowy, pendientes de validar: " + ", ".join(r["nuevas_en_appflowy"]))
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
    sql = "SELECT c.*, m.estado_sync FROM causas c LEFT JOIN mapeo_ids m ON m.causa_id=c.id WHERE TRUE"
    p = []
    if estado:
        sql += " AND estado_procesal=%s"
        p.append(estado)
    if responsable:
        sql += " AND responsable=%s"
        p.append(responsable)
    filas = db.q(sql + " ORDER BY numero_expediente", p)
    pend = (db.config_get("ultima_sync") or {}).get("resumen", {}).get("nuevas_en_appflowy", [])
    return render(req, "causas.html", causas=filas, ESTADOS=ESTADOS, RESPONSABLES=RESPONSABLES, f_estado=estado,
                  f_resp=responsable, pendientes_af=pend)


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
    return volver(req, f"/causas/{causa['id']}", aviso=f"Causa {causa['numero_expediente']} registrada en Lucern, AppFlowy y OpenContracts.")


@app.post("/causas/incorporar")
def incorporar(req: Request, expediente: str = Form(...)):
    u = usuario(req)
    causa, errores = s.incorporar_desde_appflowy(expediente.strip().upper(), u["usuario"], u["rol"])
    if errores:
        return volver(req, "/causas", errores=errores)
    return volver(req, f"/causas/{causa['id']}", aviso=f"Causa {expediente} validada e incorporada desde AppFlowy.")


@app.get("/causas/{cid}", response_class=HTMLResponse)
def detalle(req: Request, cid: int):
    c = db.q1("SELECT c.*, m.* FROM causas c LEFT JOIN mapeo_ids m ON m.causa_id=c.id WHERE c.id=%s", (cid,))
    if not c:
        return volver(req, "/causas", errores=["La causa no existe."])
    k = s.cfg()
    return render(req, "causa.html", c=c, k=k,
                  docs=db.q("SELECT * FROM documentos WHERE causa_id=%s ORDER BY subido_en", (cid,)),
                  borradores=db.q("SELECT * FROM borradores WHERE causa_id=%s ORDER BY creado_en DESC", (cid,)),
                  tareas=db.q("SELECT * FROM tareas WHERE causa_id=%s ORDER BY creado_en DESC", (cid,)),
                  hallazgos=db.q("SELECT * FROM hallazgos WHERE causa_id=%s ORDER BY id", (cid,)),
                  bit=db.q("SELECT * FROM bitacora WHERE causa=%s ORDER BY id DESC LIMIT 25", (c["numero_expediente"],)),
                  ESTADOS=ESTADOS, RESPONSABLES=RESPONSABLES, TIPOS=TIPOS_ESCRITO, TIPOS_EVENTO=TIPOS_EVENTO,
                  ESTADOS_OFICIO=ESTADOS_OFICIO, MODELOS=list(k["af_modelos"].keys()),
                  url_af=AppFlowy.url_vista(c["af_workspace_id"], k["af_causas_view"], c["af_row_id"]) if c.get("af_row_id") else None,
                  url_oc_path=f"/c/{c['oc_creator_slug']}/{c['oc_corpus_slug']}" if c.get("oc_corpus_slug") else None)


@app.post("/causas/{cid}/estado")
async def estado(req: Request, cid: int):
    u = usuario(req)
    f = dict(await req.form())
    errores = s.actualizar_causa(cid, {"estado_procesal": f.get("estado_procesal"), "fecha_vencimiento": f.get("fecha_vencimiento") or None,
                                       "tipo_evento": f.get("tipo_evento") or None, "responsable": f.get("responsable"),
                                       "estado_oficio": f.get("estado_oficio")},
                                 u["usuario"], u["rol"])
    return volver(req, f"/causas/{cid}", aviso=None if errores else "Estado actualizado en Lucern y en AppFlowy.", errores=errores or None)


@app.post("/causas/{cid}/documentos")
async def documentos(req: Request, cid: int, tipo: str = Form(...), titulo: str = Form(...), archivo: UploadFile = File(...)):
    u = usuario(req)
    errores = s.subir_escrito(cid, tipo, titulo, archivo.filename, await archivo.read(), u["usuario"], u["rol"])
    return volver(req, f"/causas/{cid}", aviso=None if errores else f"«{titulo}» enviado a OpenContracts e indexado como {tipo}.",
                  errores=errores or None)


@app.post("/causas/{cid}/borrador")
def borrador(req: Request, cid: int, modelo: str = Form(...)):
    u = usuario(req)
    vid, errores = s.generar_borrador(cid, modelo, u["usuario"], u["rol"])
    return volver(req, f"/causas/{cid}", aviso=None if errores else f"Borrador creado en AppFlowy a partir de «{modelo}».",
                  errores=errores or None)


@app.post("/causas/{cid}/tareas")
def tarea(req: Request, cid: int, titulo: str = Form(...), responsable: str = Form(...), directrices: str = Form(""),
          fecha_limite: str = Form("")):
    u = usuario(req)
    errores = s.asignar_tarea(cid, titulo, responsable, directrices, fecha_limite or None, u["usuario"], u["rol"])
    return volver(req, f"/causas/{cid}", aviso=None if errores else "Tarea publicada en el tablero del despacho (AppFlowy).",
                  errores=errores or None)


@app.post("/causas/{cid}/extraccion")
def extraccion(req: Request, cid: int):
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
def importar(req: Request, cid: int):
    u = usuario(req)
    try:
        n = s.importar_hallazgos(cid, u["usuario"], u["rol"])
    except Exception as e:  # noqa: BLE001
        return volver(req, f"/causas/{cid}", errores=[f"No se pudo leer OpenContracts: {e}"])
    return volver(req, f"/causas/{cid}#hallazgos", aviso=f"{n} respuesta(s) nuevas del asistente de IA para revisión del juez.")


@app.post("/causas/{cid}/hallazgos/manual")
def manual(req: Request, cid: int, texto: str = Form(...), fuente: str = Form("")):
    u = usuario(req)
    s.registrar_hallazgo_manual(cid, texto, fuente, u["usuario"], u["rol"])
    return volver(req, f"/causas/{cid}#hallazgos", aviso="Hallazgo registrado para decisión del juez.")


@app.post("/hallazgos/{hid}/decision")
def decision(req: Request, hid: int, decision: str = Form(...), comentario: str = Form("")):
    u = usuario(req)
    h = db.q1("SELECT causa_id FROM hallazgos WHERE id=%s", (hid,))
    errores = s.decidir_hallazgo(hid, decision, comentario, u["usuario"], u["rol"])
    return volver(req, f"/causas/{h['causa_id']}#hallazgos", aviso=None if errores else f"Decisión registrada ({decision.lower()}) y publicada en Discussions de OpenContracts.",
                  errores=errores or None)


@app.post("/causas/{cid}/cerrar")
def cerrar(req: Request, cid: int, criterio: str = Form("")):
    u = usuario(req)
    if u["rol"] != "JUEZ":
        return volver(req, f"/causas/{cid}", errores=["Solo el juez puede cerrar la causa."])
    errores = s.cerrar_causa(cid, criterio, u["usuario"], u["rol"])
    return volver(req, f"/causas/{cid}", aviso=None if errores else "Causa cerrada: estado final enviado a AppFlowy y criterio resguardado.",
                  errores=errores or None)


# ----------------------------- auditoria -----------------------------
@app.get("/bitacora", response_class=HTMLResponse)
def bitacora(req: Request, causa: str = ""):
    if causa:
        filas = db.q("SELECT * FROM bitacora WHERE causa=%s ORDER BY id DESC LIMIT 300", (causa,))
    else:
        filas = db.q("SELECT * FROM bitacora ORDER BY id DESC LIMIT 300")
    return render(req, "bitacora.html", filas=filas, causa=causa)


@app.get("/integracion", response_class=HTMLResponse)
def integracion(req: Request):
    mapeo = db.q("SELECT c.numero_expediente, m.* FROM mapeo_ids m JOIN causas c ON c.id=m.causa_id ORDER BY c.numero_expediente")
    return render(req, "integracion.html", mapeo=mapeo, k=db.config_get("integracion") or {}, sync=db.config_get("ultima_sync"))


# ----------------------------- configuracion y usuarios -----------------------------
@app.get("/configuracion", response_class=HTMLResponse)
def configuracion(req: Request):
    u = usuario(req)
    perfil = db.obtener_usuario(u["usuario"])
    usuarios_lista = db.listar_usuarios() if u["rol"] == "JUEZ" else []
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
    act = db.actualizar_perfil(u["usuario"], primer_nombre, segundo_nombre, primer_apellido, segundo_apellido, correo)
    req.session["u"] = {
        "usuario": act["usuario"],
        "nombre": act["nombre"],
        "primer_nombre": act["primer_nombre"],
        "correo": act["correo"],
        "rol": act["rol"],
    }
    db.bitacora("Actualización de perfil de usuario", "Portal", u["usuario"], u["rol"], detalle={"correo": act["correo"]})
    return volver(req, "/configuracion", aviso="Datos personales actualizados correctamente.")


@app.post("/configuracion/clave")
def configuracion_clave(
    req: Request,
    clave_actual: str = Form(...),
    clave_nueva: str = Form(...),
    clave_confirmar: str = Form(...),
):
    u = usuario(req)
    if clave_nueva != clave_confirmar:
        return volver(req, "/configuracion", errores=["La nueva contraseña y su confirmación no coinciden."])
    err = db.cambiar_clave(u["usuario"], clave_actual, clave_nueva)
    if err:
        return volver(req, "/configuracion", errores=[err])
    db.bitacora("Cambio de contraseña", "Portal", u["usuario"], u["rol"])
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
    u = usuario(req)
    if u["rol"] != "JUEZ":
        return volver(req, "/configuracion", errores=["Solo el juez puede crear nuevos usuarios del despacho."])
    if not nuevo_usuario.strip() or not primer_nombre.strip() or not primer_apellido.strip() or "@" not in correo:
        return volver(req, "/configuracion", errores=["Complete todos los campos obligatorios con datos válidos."])
    err = db.crear_usuario(nuevo_usuario, primer_nombre, segundo_nombre, primer_apellido, segundo_apellido, correo, rol, clave)
    if err:
        return volver(req, "/configuracion", errores=[err])
    db.bitacora("Registro de usuario del despacho", "Portal", u["usuario"], u["rol"], detalle={"nuevo_usuario": nuevo_usuario.strip().lower(), "rol": rol})
    return volver(req, "/configuracion", aviso=f"Usuario «{nuevo_usuario.strip().lower()}» creado correctamente.")
