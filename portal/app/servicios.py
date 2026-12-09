"""Logica de integracion del Portal Unico: aprovisionamiento, registro de causas,
sincronizacion AppFlowy <-> BD puente <-> OpenContracts, borradores, tareas y hallazgos."""
import json
import os
import re
from datetime import date, datetime, timezone

from . import db
from .appflowy import AppFlowy, AppFlowyError, ESPACIO, doc
from .opencontracts import OpenContracts, OpenContractsError
from .validaciones import (ESTADOS, ESTADOS_OFICIO, ESTADOS_TAREA, MATERIAS, PROCEDIMIENTOS, RESPONSABLES, TIPOS_CRITERIO,
                           TIPOS_ESCRITO, TIPOS_EVENTO,
                           PATRON_EXPEDIENTE, validar_causa)

af = AppFlowy()
oc = OpenContracts()

# Campos de la base "Causas" en AppFlowy (nombre, tipo, opciones). Son las 10 propiedades evaluadas en el SRS
# (Fig. A34) más dos que exige la integración: Procedimiento (lo usan los criterios, RF-AF-10) y el enlace al
# expediente digital de OpenContracts. "Fecha de vencimiento" va primero porque la vista de calendario usa
# el primer campo de fecha.
CAMPOS_CAUSAS = [
    ("Fecha de vencimiento", 2, None),
    ("Demandante", 0, None), ("Demandado", 0, None),
    ("Materia", 3, MATERIAS), ("Procedimiento", 3, PROCEDIMIENTOS),
    ("Fecha de ingreso", 2, None), ("Estado procesal", 3, ESTADOS), ("Tipo de evento", 3, TIPOS_EVENTO),
    ("Responsable", 3, RESPONSABLES), ("Estado de oficio", 3, ESTADOS_OFICIO),
    ("Expediente digital (OpenContracts)", 6, None),
]
CAMPOS_TAREAS = [("Expediente", 0, None), ("Responsable", 3, RESPONSABLES), ("Fecha límite", 2, None),
                 ("Directrices del juez", 0, None), ("Estado de la tarea", 3, ESTADOS_TAREA)]
CAMPOS_CRITERIOS = [("Materia", 3, MATERIAS), ("Procedimiento", 3, PROCEDIMIENTOS), ("Tipo", 3, TIPOS_CRITERIO),
                    ("Fuente", 0, None),
                    ("Expediente de origen", 0, None), ("Fecha", 2, None)]
TIPO_FECHA = {"date_format": 4, "time_format": 1, "timezone_id": "America/Caracas"}
TIPO_USD = {"format": 1, "scale": 2, "symbol": "USD", "name": "Number"}

MODELOS = {
    "Auto de admisión": doc(
        ("h1", "Auto de admisión"),
        ("p", "REPÚBLICA BOLIVARIANA DE VENEZUELA — JUZGADO TERCERO DE PRIMERA INSTANCIA EN LO CIVIL, MERCANTIL, TRÁNSITO Y BANCARIO DE LA CIRCUNSCRIPCIÓN JUDICIAL DEL ÁREA METROPOLITANA DE CARACAS"),
        ("p", "Caracas, [FECHA]. ASUNTO: [N.º DE EXPEDIENTE]"),
        ("p", "Vista la anterior demanda presentada por [APODERADO], en su carácter de apoderado judicial de [PARTE ACTORA], contra [PARTE DEMANDADA], por [MATERIA], este Tribunal, por cuanto la misma no es contraria al orden público, a las buenas costumbres o a alguna disposición expresa de la ley, la ADMITE cuanto ha lugar en derecho y ordena su tramitación por el procedimiento [PROCEDIMIENTO]."),
        ("p", "Se ordena el emplazamiento de la parte demandada para que comparezca dentro de los veinte (20) días de despacho siguientes a la constancia en autos de su citación (art. 344 CPC). Líbrese compulsa."),
        ("p", "EL JUEZ — LA SECRETARIA")),
    "Auto de citación (compulsa)": doc(
        ("h1", "Compulsa de citación"),
        ("p", "Se ordena citar a [PARTE DEMANDADA], en la persona de [REPRESENTANTE], para que comparezca ante este Tribunal dentro de los veinte (20) días de despacho siguientes a la constancia en autos de su citación."),
        ("p", "Expediente: [N.º DE EXPEDIENTE]. EL JUEZ — LA SECRETARIA")),
    "Sentencia definitiva (estructura art. 243 CPC)": doc(
        ("h1", "Sentencia definitiva"),
        ("h2", "Identificación (art. 243, ordinales 1.° y 2.° CPC)"),
        ("li", "Tribunal: [TRIBUNAL]"), ("li", "Parte actora y apoderado: [PARTE ACTORA]"),
        ("li", "Parte demandada y apoderado: [PARTE DEMANDADA]"), ("li", "Motivo: [MATERIA]"),
        ("h2", "I. Narrativa (síntesis de la controversia)"), ("p", "[SÍNTESIS CLARA, PRECISA Y LACÓNICA]"),
        ("h2", "II. Motiva (motivos de hecho y de derecho)"), ("p", "[ANÁLISIS DE PRUEBAS Y NORMAS APLICABLES]"),
        ("h2", "III. Dispositiva (decisión expresa, positiva y precisa)"), ("p", "[DECISIÓN Y CONDENA]"),
        ("quote", "Antes de firmar: verificar nombres de las partes, operaciones aritméticas y coherencia entre narrativa y motiva.")),
}


CRITERIOS_INICIALES = [
    ("Cómputo de lapsos probatorios en días de despacho", "Civil", "Ordinario", "Criterio reiterado",
     "Los lapsos procesales se computan por días de despacho del tribunal (art. 197 CPC). Antes de fijar un vencimiento, "
     "verificar el libro diario y el calendario judicial."),
    ("Validez probatoria de transferencias bancarias digitales", "Mercantil", "Ordinario", "Criterio reiterado",
     "La impresión del comprobante electrónico de una transferencia se valora como prueba si no es impugnada; si se "
     "impugna, se ratifica con prueba de informes a la entidad bancaria."),
    ("Revisar nombres y montos antes de firmar", "Mercantil", "Breve", "Nota colaborativa",
     "Nota del equipo: antes de pasar un borrador al juez, comparar el nombre de las partes y las operaciones "
     "aritméticas de la dispositiva con el libelo y la contestación."),
]


def ahora():
    return datetime.now(timezone.utc)


# ======================= APROVISIONAMIENTO =======================
def aprovisionar(usuario="sistema"):
    """Crea (si no existen) la estructura de trabajo del tribunal en AppFlowy y OpenContracts."""
    ws = af.workspace_id()
    raiz = af.carpeta(ws, depth=3)
    general = af.buscar_hijo(raiz, "General")
    for pag in (general or {}).get("children", []):  # paginas de bienvenida en ingles que AppFlowy crea por defecto
        if pag["name"] in ("Getting started", "To-dos"):
            af.a_papelera(ws, pag["view_id"])
    espacio = af.buscar_hijo(raiz, ESPACIO)
    esp_id = espacio["view_id"] if espacio else af.crear_espacio(ws, ESPACIO)
    nodo = af.carpeta(ws, root=esp_id, depth=3)
    cfg = {"af_workspace_id": ws, "af_espacio_id": esp_id}

    def asegurar_db(nombre, layout, campos, vista_inicial, vistas=()):
        n = af.buscar_hijo(nodo, nombre)
        if n:
            vid, dbid = n["view_id"], n["extra"]["database_id"]
        else:
            r = af.crear_pagina(ws, esp_id, layout, nombre)
            vid, dbid = r["view_id"], r["database_id"]
        hijos = af.carpeta(ws, root=vid, depth=1).get("children", [])
        nombres = {h["name"] for h in hijos}
        for h in hijos:  # la vista que AppFlowy crea por defecto se llama "Grid"/"Board": se le da nombre en español
            if h["name"] in ("Grid", "Board", "Calendar"):
                af.renombrar(ws, h["view_id"], vista_inicial)
                nombres.add(vista_inicial)
        for nombre_vista, lay in vistas:
            if nombre_vista not in nombres:
                af.agregar_vista(ws, vid, lay, nombre_vista, dbid)
        existentes = {c["name"] for c in af.campos(ws, dbid)}
        for nombre_campo, tipo, opciones in campos:
            if nombre_campo not in existentes:
                to = TIPO_FECHA if tipo == 2 else TIPO_USD if tipo == 1 else None
                af.agregar_campo(ws, dbid, nombre_campo, tipo, opciones=opciones, type_option=to)
        return vid, dbid

    cfg["af_causas_view"], cfg["af_causas_db"] = asegurar_db(
        "Causas", 1, CAMPOS_CAUSAS, "Listado general",
        vistas=[("Calendario judicial", 3), ("Consulta parametrizada", 1), ("Oficios pendientes", 1)])
    cfg["af_tareas_view"], cfg["af_tareas_db"] = asegurar_db("Tablero de tareas del despacho", 2, CAMPOS_TAREAS, "Tablero Kanban",
        vistas=[("Lista de tareas", 1)])
    cfg["af_criterios_view"], cfg["af_criterios_db"] = asegurar_db("Criterios jurídicos y notas", 1, CAMPOS_CRITERIOS, "Criterios por materia")

    # Criterios y notas iniciales del despacho (los mismos temas de la Fig. A50 del SRS)
    ws_, dbc = ws, cfg["af_criterios_db"]
    prim = _campo_primario(ws_, dbc)
    if not any((f["cells"].get(prim) or "").strip() for f in af.filas(ws_, dbc)):  # filas vacias de AppFlowy no cuentan
        for titulo, mat, proc, tipo, texto in CRITERIOS_INICIALES:
            af.upsert_fila(ws_, dbc, f"criterio|{titulo}", {prim: titulo, "Materia": mat, "Procedimiento": proc, "Tipo": tipo,
                                                         "Fuente": "Despacho", "Fecha": "2026-11-20"}, documento=texto)

    repo = af.buscar_hijo(nodo, "Repositorio del tribunal")
    repo_id = repo["view_id"] if repo else af.crear_pagina(ws, esp_id, 0, "Repositorio del tribunal", doc(
        ("h1", "Repositorio del tribunal"),
        ("p", "Modelos base aprobados por el juez. Para usar uno, duplíquelo: el original no se modifica."),
    ))["view_id"]
    nodo_repo = af.carpeta(ws, root=repo_id, depth=2)
    modelos = {}
    for nombre, contenido in MODELOS.items():
        titulo = f"Modelo base – {nombre}"
        n = af.buscar_hijo(nodo_repo, titulo)
        modelos[nombre] = n["view_id"] if n else af.crear_pagina(ws, repo_id, 0, titulo, contenido)["view_id"]
    borr = af.buscar_hijo(nodo, "Borradores por causa")
    cfg["af_borradores_id"] = borr["view_id"] if borr else af.crear_pagina(ws, esp_id, 0, "Borradores por causa", doc(
        ("h1", "Borradores por causa"), ("p", "Documentos generados por el Portal Lucern a partir de los modelos base.")))["view_id"]
    cfg["af_repositorio_id"] = repo_id
    cfg["af_modelos"] = modelos

    ls_id, etiquetas = oc.asegurar_labelset()
    cfg["oc_labelset_id"] = ls_id
    cfg["oc_etiquetas"] = etiquetas
    juris = oc.buscar_corpus("Jurisprudencia y normativas")
    if juris:
        cfg["oc_juris_id"] = juris[0]["id"]
    else:
        cfg["oc_juris_id"] = oc.crear_corpus("Jurisprudencia y normativas",
                                             "Código Civil, Código de Procedimiento Civil y criterios de consulta del despacho.", ls_id)
    db.config_set("integracion", cfg)
    db.bitacora("Aprovisionar estructura de trabajo", "AppFlowy + OpenContracts", usuario, detalle=cfg)
    return cfg


def cfg():
    c = db.config_get("integracion")
    if not c:
        c = aprovisionar()
    return c


# ======================= CAUSAS =======================
def _celdas_causa(c, url_oc=None):
    celdas = {
        "Demandante": c["demandante"], "Demandado": c["demandado"], "Materia": c["materia"],
        "Procedimiento": c["procedimiento"], "Estado procesal": c["estado_procesal"],
        "Fecha de ingreso": str(c["fecha_ingreso"]), "Responsable": c.get("responsable") or "",
        "Estado de oficio": c.get("estado_oficio") or "Sin oficios",
        "Fecha de vencimiento": str(c["fecha_vencimiento"]) if c.get("fecha_vencimiento") else "",
        "Tipo de evento": c.get("tipo_evento") or "",
    }
    if url_oc:
        celdas["Expediente digital (OpenContracts)"] = url_oc
    return celdas


def _campo_primario(ws, dbid):
    return next(f["name"] for f in af.campos(ws, dbid) if f["is_primary"])


def filas_appflowy_por_expediente():
    k = cfg()
    prim = _campo_primario(k["af_workspace_id"], k["af_causas_db"])
    res = {}
    for f in af.filas(k["af_workspace_id"], k["af_causas_db"]):
        exp = (f["cells"].get(prim) or "").strip().upper()
        if exp:
            res.setdefault(exp, []).append(f)
    return res, prim


def registrar_causa(datos, usuario, rol, origen="portal"):
    """Valida y registra una causa en la BD puente, AppFlowy y OpenContracts (con compensacion si falla)."""
    k = cfg()
    try:
        en_af, _ = filas_appflowy_por_expediente()
    except AppFlowyError:
        en_af = {}
    errores = validar_causa(
        datos,
        existe_en_puente=lambda e: db.q1("SELECT 1 FROM causas WHERE numero_expediente=%s", (e,)) is not None,
        existe_en_appflowy=lambda e: origen == "portal" and e in en_af,
    )
    if errores:
        db.bitacora("Registro de causa rechazado por validación", "Portal", usuario, rol,
                    datos.get("numero_expediente"), {"errores": errores}, "RECHAZADO")
        return None, errores

    exp = datos["numero_expediente"]
    causa = db.q1("""INSERT INTO causas (numero_expediente, demandante, demandado, materia, procedimiento,
        estado_procesal, fecha_ingreso, fecha_vencimiento, tipo_evento, responsable, estado_oficio, origen, creado_por)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *""",
                  (exp, datos["demandante"].strip(), datos["demandado"].strip(), datos["materia"], datos["procedimiento"],
                   datos.get("estado_procesal") or "Ingreso de libelo", datos["fecha_ingreso"],
                   datos.get("fecha_vencimiento") or None, datos.get("tipo_evento") or None,
                   datos.get("responsable") or None, datos.get("estado_oficio") or "Sin oficios",
                   origen, usuario))
    db.bitacora("Causa registrada en la tabla maestra", "Portal (BD puente)", usuario, rol, exp,
                {"id": causa["id"], "origen": origen})
    corpus_id = None
    try:
        corpus_id = oc.crear_corpus(f"Expediente {exp}",
                                    f"{causa['demandante']} contra {causa['demandado']} — {causa['materia']}",
                                    k["oc_labelset_id"])
        cor = oc.corpus(corpus_id)
        url_oc = oc.url_corpus(cor["creator"]["slug"], cor["slug"])
        db.bitacora("Corpus del expediente creado", "OpenContracts", usuario, rol, exp, {"corpus_id": corpus_id})
        fila = af.upsert_fila(k["af_workspace_id"], k["af_causas_db"], exp,
                              {**_celdas_causa(causa, url_oc), _campo_primario(k["af_workspace_id"], k["af_causas_db"]): exp},
                              documento=f"# {exp}\n{causa['demandante']} contra {causa['demandado']}\n\nMateria: {causa['materia']}. "
                                        f"Registrada desde el Portal Lucern.")
        db.bitacora("Fila de la causa creada", "AppFlowy", usuario, rol, exp, {"row_id": fila})
        db.q("""INSERT INTO mapeo_ids (causa_id, af_workspace_id, af_database_id, af_row_id, oc_corpus_id, oc_corpus_slug,
                 oc_creator_slug, estado_sync, sincronizado_en) VALUES (%s,%s,%s,%s,%s,%s,%s,'sincronizada',now())""",
             (causa["id"], k["af_workspace_id"], k["af_causas_db"], fila, corpus_id, cor["slug"], cor["creator"]["slug"]))
        db.bitacora("Mapeo de identificadores guardado", "Portal (BD puente)", usuario, rol, exp,
                    {"af_row_id": fila, "oc_corpus_id": corpus_id})
        return causa, []
    except (AppFlowyError, OpenContractsError) as e:
        db.q("DELETE FROM causas WHERE id=%s", (causa["id"],))
        db.bitacora("Registro revertido por error de integración", "Portal", usuario, rol, exp,
                    {"error": str(e), "corpus_creado": corpus_id}, "ERROR")
        return None, [f"No se pudo completar el registro en las aplicaciones: {e}. No se guardó nada."]


def actualizar_causa(causa_id, cambios, usuario, rol):
    c = db.q1("SELECT * FROM causas WHERE id=%s", (causa_id,))
    m = db.q1("SELECT * FROM mapeo_ids WHERE causa_id=%s", (causa_id,))
    permitidos = {"estado_procesal", "fecha_vencimiento", "tipo_evento", "responsable", "estado_oficio"}
    cambios = {k: v for k, v in cambios.items() if k in permitidos}
    if cambios.get("estado_procesal") and cambios["estado_procesal"] not in ESTADOS:
        return ["Estado procesal no válido."]
    if cambios.get("estado_oficio") and cambios["estado_oficio"] not in ESTADOS_OFICIO:
        return ["Estado de oficio no válido."]
    if cambios.get("fecha_vencimiento") and str(cambios["fecha_vencimiento"]) < str(c["fecha_ingreso"]):
        return ["La fecha de vencimiento no puede ser anterior al ingreso."]
    if not cambios.get("fecha_vencimiento"):
        cambios["fecha_vencimiento"] = None
        cambios["tipo_evento"] = None
    elif cambios.get("tipo_evento") not in TIPOS_EVENTO:
        return ["Indique el tipo de evento de la fecha de vencimiento."]
    sets = ", ".join(f"{k}=%s" for k in cambios)
    c2 = db.q1(f"UPDATE causas SET {sets}, actualizado_en=now() WHERE id=%s RETURNING *", (*cambios.values(), causa_id))
    try:
        af.upsert_fila(m["af_workspace_id"], m["af_database_id"], c["numero_expediente"], _celdas_causa(c2))
        db.q("UPDATE mapeo_ids SET sincronizado_en=now(), estado_sync='sincronizada' WHERE causa_id=%s", (causa_id,))
        db.bitacora("Causa actualizada y sincronizada", "Portal → AppFlowy", usuario, rol, c["numero_expediente"],
                    {"antes": {k: str(c[k]) for k in cambios}, "despues": {k: str(v) for k, v in cambios.items()}})
    except AppFlowyError as e:
        db.q("UPDATE mapeo_ids SET estado_sync='error' WHERE causa_id=%s", (causa_id,))
        db.bitacora("Error al sincronizar con AppFlowy", "AppFlowy", usuario, rol, c["numero_expediente"], {"error": str(e)}, "ERROR")
        return [f"Se guardó en el portal, pero AppFlowy no respondió: {e}"]
    return []


# ======================= SINCRONIZACION =======================
def _fecha_celda(v):
    if isinstance(v, dict) and v.get("pretty_start_date"):
        return v["pretty_start_date"]
    return None


def _sel(v):
    if isinstance(v, list):
        return v[0] if v else None
    return v or None


def sincronizar(usuario="sincronizador", rol=None):
    """Lee AppFlowy y OpenContracts y actualiza la tabla maestra. Detecta cambios hechos fuera del portal,
    causas creadas directamente en AppFlowy y expedientes duplicados."""
    k = cfg()
    resumen = {"actualizadas": 0, "nuevas_en_appflowy": [], "duplicados": [], "invalidas": [], "documentos_oc": 0}
    filas, prim = filas_appflowy_por_expediente()
    for exp, lista in filas.items():
        if len(lista) > 1:
            resumen["duplicados"].append(exp)
        f = lista[0]
        cel = f["cells"]
        c = db.q1("SELECT c.*, m.af_row_id FROM causas c LEFT JOIN mapeo_ids m ON m.causa_id=c.id WHERE numero_expediente=%s", (exp,))
        if not c:
            if not PATRON_EXPEDIENTE.match(exp):
                resumen["invalidas"].append(exp)
            else:
                resumen["nuevas_en_appflowy"].append(exp)
            continue
        nuevos = {
            "estado_procesal": _sel(cel.get("Estado procesal")) or c["estado_procesal"],
            "fecha_vencimiento": _fecha_celda(cel.get("Fecha de vencimiento")),
            "tipo_evento": _sel(cel.get("Tipo de evento")),
            "responsable": _sel(cel.get("Responsable")),
            "estado_oficio": _sel(cel.get("Estado de oficio")) or "Sin oficios",
        }
        difs = {kk: v for kk, v in nuevos.items() if str(v or "") != str(c[kk] or "")}
        if difs:
            sets = ", ".join(f"{kk}=%s" for kk in difs)
            db.q(f"UPDATE causas SET {sets}, actualizado_en=now() WHERE id=%s", (*difs.values(), c["id"]))
            db.bitacora("Cambio detectado en AppFlowy y copiado a la tabla maestra", "AppFlowy → Portal", usuario, rol, exp,
                        {kk: {"antes": str(c[kk]), "ahora": str(v)} for kk, v in difs.items()})
            resumen["actualizadas"] += 1
        db.q("UPDATE mapeo_ids SET sincronizado_en=now(), estado_sync=%s WHERE causa_id=%s",
             ("duplicado" if exp in resumen["duplicados"] else "sincronizada", c["id"]))
    for m in db.q("SELECT m.*, c.numero_expediente FROM mapeo_ids m JOIN causas c ON c.id=m.causa_id"):
        try:
            cor = oc.corpus(m["oc_corpus_id"])
            for e in cor["documents"]["edges"]:
                n = e["node"]
                db.q("UPDATE documentos SET oc_document_slug=%s WHERE oc_document_id=%s", (n["slug"], n["id"]))
                resumen["documentos_oc"] += 1
        except OpenContractsError:
            pass
    if resumen["nuevas_en_appflowy"] or resumen["duplicados"] or resumen["invalidas"]:
        db.bitacora("Alertas de sincronización", "AppFlowy → Portal", usuario, rol, None, resumen, "ALERTA")
    db.config_set("ultima_sync", {"fecha": ahora().isoformat(), "resumen": resumen})
    return resumen


def incorporar_desde_appflowy(exp, usuario, rol):
    """Incorpora a Lucern una causa que la secretaría cargó directamente en AppFlowy."""
    filas, prim = filas_appflowy_por_expediente()
    if exp not in filas:
        return None, ["La causa ya no está en AppFlowy."]
    cel = filas[exp][0]["cells"]
    datos = {"numero_expediente": exp, "demandante": cel.get("Demandante") or "", "demandado": cel.get("Demandado") or "",
             "materia": _sel(cel.get("Materia")) or "", "procedimiento": _sel(cel.get("Procedimiento")) or "",
             "estado_procesal": _sel(cel.get("Estado procesal")) or "Ingreso de libelo",
             "fecha_ingreso": _fecha_celda(cel.get("Fecha de ingreso")) or "",
             "fecha_vencimiento": _fecha_celda(cel.get("Fecha de vencimiento")), "tipo_evento": _sel(cel.get("Tipo de evento")),
             "responsable": _sel(cel.get("Responsable")), "estado_oficio": _sel(cel.get("Estado de oficio")) or "Sin oficios"}
    return registrar_causa(datos, usuario, rol, origen="appflowy")


# ======================= DOCUMENTOS (OpenContracts) =======================
def subir_escrito(causa_id, tipo, titulo, nombre_archivo, contenido, usuario, rol):
    if tipo not in TIPOS_ESCRITO:
        return ["Tipo de escrito no válido."]
    if not contenido.startswith(b"%PDF"):
        return ["El archivo debe ser un PDF."]
    k = cfg()
    c = db.q1("SELECT c.*, m.oc_corpus_id FROM causas c JOIN mapeo_ids m ON m.causa_id=c.id WHERE c.id=%s", (causa_id,))
    try:
        d = oc.subir_documento(c["oc_corpus_id"], nombre_archivo, contenido, titulo,
                               f"{tipo} — expediente {c['numero_expediente']}")
        oc.etiquetar_tipo(c["oc_corpus_id"], d["id"], k["oc_etiquetas"][tipo])
    except OpenContractsError as e:
        db.bitacora("Error al subir escrito", "OpenContracts", usuario, rol, c["numero_expediente"], {"error": str(e)}, "ERROR")
        return [f"OpenContracts no aceptó el documento: {e}"]
    db.q("INSERT INTO documentos (causa_id, tipo_escrito, titulo, archivo, oc_document_id, oc_document_slug, subido_por) "
         "VALUES (%s,%s,%s,%s,%s,%s,%s)", (causa_id, tipo, titulo, nombre_archivo, d["id"], d.get("slug"), usuario))
    db.bitacora(f"Escrito indexado como «{tipo}»", "OpenContracts", usuario, rol, c["numero_expediente"],
                {"documento": titulo, "oc_document_id": d["id"]})
    return []


def subir_normativa(titulo, nombre_archivo, contenido, usuario="sistema"):
    k = cfg()
    d = oc.subir_documento(k["oc_juris_id"], nombre_archivo, contenido, titulo, "Normativa de consulta")
    db.bitacora("Normativa cargada en el corpus de consulta", "OpenContracts", usuario, detalle={"documento": titulo})
    return d


# ======================= BORRADORES Y TAREAS (AppFlowy) =======================
def generar_borrador(causa_id, modelo, usuario, rol):
    k = cfg()
    c = db.q1("SELECT * FROM causas WHERE id=%s", (causa_id,))
    origen = k["af_modelos"].get(modelo)
    if not origen:
        return None, ["Modelo no encontrado en el repositorio."]
    ws = k["af_workspace_id"]
    sufijo = f" · {c['numero_expediente']} · {datetime.now().strftime('%H%M%S')}"
    nombre = f"Borrador · {modelo} · {c['numero_expediente']}"
    try:
        nuevo = None
        if os.environ.get("BORRADOR_MODO", "duplicar") == "duplicar":
            try:
                af.duplicar(ws, origen, sufijo)
                nodo = af.carpeta(ws, root=k["af_repositorio_id"], depth=2)
                nuevo = next((n for n in nodo.get("children", []) if n["name"].endswith(sufijo)), None)
            except AppFlowyError:
                nuevo = None
        if nuevo:
            af.renombrar(ws, nuevo["view_id"], nombre)
            af.mover(ws, nuevo["view_id"], k["af_borradores_id"])
        else:
            # Si el servicio de duplicado de AppFlowy no responde, el portal crea la copia con el contenido del
            # modelo base. En ambos casos el modelo original del repositorio no se modifica (RF-AF-09).
            nuevo = {"view_id": af.crear_pagina(ws, k["af_borradores_id"], 0, nombre, MODELOS[modelo])["view_id"]}
        af.agregar_bloques(ws, nuevo["view_id"], [
            {"type": "callout", "data": {"delta": [{"insert": f"Datos de la causa (desde el Portal Lucern): expediente {c['numero_expediente']} · "
                                                              f"actora {c['demandante']} · demandada {c['demandado']} · "
                                                              f"materia {c['materia']} · procedimiento {c['procedimiento']}."}],
                                         "icon": "⚖️"}}])
    except AppFlowyError as e:
        db.bitacora("Error al generar borrador", "AppFlowy", usuario, rol, c["numero_expediente"], {"error": str(e)}, "ERROR")
        return None, [str(e)]
    db.q("INSERT INTO borradores (causa_id, modelo, af_view_id, creado_por) VALUES (%s,%s,%s,%s)",
         (causa_id, modelo, nuevo["view_id"], usuario))
    db.bitacora(f"Borrador generado desde «{modelo}» (el modelo original no se modifica)", "AppFlowy", usuario, rol,
                c["numero_expediente"], {"view_id": nuevo["view_id"]})
    return nuevo["view_id"], []


def asignar_tarea(causa_id, titulo, responsable, directrices, fecha_limite, usuario, rol):
    k = cfg()
    c = db.q1("SELECT * FROM causas WHERE id=%s", (causa_id,))
    if not titulo.strip() or responsable not in RESPONSABLES:
        return ["La tarea necesita un título y un responsable válido."]
    ws, dbt = k["af_workspace_id"], k["af_tareas_db"]
    prim = _campo_primario(ws, dbt)
    celdas = {prim: titulo.strip(), "Expediente": c["numero_expediente"], "Responsable": responsable,
              "Directrices del juez": directrices or "", "Estado de la tarea": ESTADOS_TAREA[0]}
    if fecha_limite:
        celdas["Fecha límite"] = str(fecha_limite)
    estado_col = next((f["name"] for f in af.campos(ws, dbt) if f["field_type_id"] == 3 and f["name"] not in
                       ("Responsable", "Estado de la tarea")), None)
    if estado_col:
        celdas[estado_col] = _opcion_inicial_tablero(ws, dbt, estado_col)
    pasos = "\n".join(f"- [ ] {p.strip()}" for p in (directrices or "").split(";") if p.strip())
    try:
        fila = af.upsert_fila(ws, dbt, f"{c['numero_expediente']}|{titulo.strip()}", celdas,
                              documento=f"# Directrices del juez\n{pasos or 'Sin directrices.'}\n\n"
                                        f"Retroalimentación del {date.today():%d/%m/%Y}: pendiente.")
    except AppFlowyError as e:
        return [str(e)]
    db.q("INSERT INTO tareas (causa_id, titulo, responsable, directrices, fecha_limite, af_row_id, creado_por) "
         "VALUES (%s,%s,%s,%s,%s,%s,%s)", (causa_id, titulo.strip(), responsable, directrices, fecha_limite or None, fila, usuario))
    db.bitacora(f"Tarea asignada a {responsable}", "AppFlowy (tablero)", usuario, rol, c["numero_expediente"],
                {"tarea": titulo, "row_id": fila})
    return []


def _opcion_inicial_tablero(ws, dbt, col):
    for f in af.campos(ws, dbt):
        if f["name"] == col:
            ops = (f.get("type_option") or {}).get("content", {}).get("options", [])
            return ops[0]["name"] if ops else ""
    return ""


def cerrar_causa(causa_id, criterio, usuario, rol):
    k = cfg()
    c = db.q1("SELECT * FROM causas WHERE id=%s", (causa_id,))
    errores = actualizar_causa(causa_id, {"estado_procesal": "Cierre", "fecha_vencimiento": None,
                                          "responsable": "Secretaría", "estado_oficio": c["estado_oficio"]}, usuario, rol)
    if errores:
        return errores
    if criterio.strip():
        ws, dbc = k["af_workspace_id"], k["af_criterios_db"]
        prim = _campo_primario(ws, dbc)
        af.upsert_fila(ws, dbc, f"criterio|{c['numero_expediente']}",
                       {prim: criterio.strip()[:180], "Materia": c["materia"], "Procedimiento": c["procedimiento"],
                        "Tipo": "Criterio reiterado", "Fuente": "Sentencia del despacho", "Expediente de origen": c["numero_expediente"],
                        "Fecha": str(date.today())}, documento=criterio.strip())
        db.bitacora("Criterio jurídico resguardado", "AppFlowy (criterios)", usuario, rol, c["numero_expediente"],
                    {"criterio": criterio.strip()[:300]})
    db.bitacora("Causa cerrada: sentencia publicada y estado «Cierre»", "Portal → AppFlowy", usuario, rol, c["numero_expediente"])
    return []


# ======================= HALLAZGOS DE IA (OpenContracts) =======================
def importar_hallazgos(causa_id, usuario, rol):
    """Trae las respuestas del asistente de IA de OpenContracts sobre el expediente, con sus fuentes,
    para que el juez las apruebe o rechace en el portal."""
    c = db.q1("SELECT c.*, m.oc_corpus_id FROM causas c JOIN mapeo_ids m ON m.causa_id=c.id WHERE c.id=%s", (causa_id,))
    nuevos = 0
    for conv in oc.conversaciones(c["oc_corpus_id"]):
        pregunta = None
        for msg in oc.mensajes(conv["id"]):
            tipo = (msg.get("msgType") or "").upper()
            if tipo == "HUMAN":
                pregunta = msg["content"]
            elif tipo in ("LLM", "AGENT", "ASSISTANT") and msg["content"].strip():
                data = msg.get("data") or {}
                fuentes = data.get("sources") or data.get("source_annotations") or []
                r = db.q("""INSERT INTO hallazgos (causa_id, oc_message_id, oc_conversation_id, pregunta, respuesta, fuentes)
                            VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (oc_message_id) DO NOTHING RETURNING id""",
                         (causa_id, msg["id"], conv["id"], pregunta, msg["content"], json.dumps(fuentes, ensure_ascii=False)))
                nuevos += len(r)
    db.bitacora("Respuestas de IA importadas para revisión del juez", "OpenContracts → Portal", usuario, rol,
                c["numero_expediente"], {"nuevas": nuevos})
    return nuevos


COLUMNAS_EXTRACCION = [
    ("Demandante", "¿Quién es la parte demandante? Indique nombre completo e identificación."),
    ("Demandado", "¿Quién es la parte demandada? Indique nombre completo e identificación."),
    ("Fecha de la demanda", "¿En qué fecha se presentó o se fechó el libelo de demanda? Responda en formato DD/MM/AAAA."),
    ("Pretensión principal", "¿Cuál es la pretensión principal del demandante y su monto, si lo hay?"),
]


def preparar_extraccion(causa_id, usuario, rol, iniciar=False):
    """Prepara en OpenContracts la extracción 'Datos clave de expedientes' sobre los escritos de la causa
    (RF-OC de extracción). Ejecutarla requiere la clave de Gemini configurada."""
    c = db.q1("SELECT c.*, m.oc_corpus_id, m.oc_extract_id FROM causas c JOIN mapeo_ids m ON m.causa_id=c.id WHERE c.id=%s",
              (causa_id,))
    if not c or not c["oc_corpus_id"]:
        return None, ["La causa no tiene expediente digital en OpenContracts."]
    if c["oc_extract_id"]:
        return c["oc_extract_id"], []
    docs = [e["node"]["id"] for e in oc.corpus(c["oc_corpus_id"])["documents"]["edges"]
            if not e["node"]["title"].upper().endswith(".CAML")]  # se omite el Readme que crea OpenContracts
    ex_id = oc.crear_extraccion(c["oc_corpus_id"], f"Datos clave de expedientes — {c['numero_expediente']}",
                                COLUMNAS_EXTRACCION, docs, iniciar=iniciar)
    db.q("UPDATE mapeo_ids SET oc_extract_id=%s WHERE causa_id=%s", (ex_id, causa_id))
    db.bitacora("Extracción de datos clave preparada", "Portal → OpenContracts", usuario, rol,
                c["numero_expediente"], {"extract": ex_id, "documentos": len(docs), "iniciada": iniciar})
    return ex_id, []


def registrar_hallazgo_manual(causa_id, texto, fuente, usuario, rol):
    c = db.q1("SELECT * FROM causas WHERE id=%s", (causa_id,))
    db.q("INSERT INTO hallazgos (causa_id, pregunta, respuesta, fuentes) VALUES (%s,%s,%s,%s)",
         (causa_id, "Hallazgo registrado por el despacho", texto, json.dumps([{"cita": fuente}], ensure_ascii=False)))
    db.bitacora("Hallazgo registrado para decisión del juez", "Portal", usuario, rol, c["numero_expediente"], {"texto": texto[:200]})


def decidir_hallazgo(hallazgo_id, decision, comentario, usuario, rol):
    if rol != "JUEZ":
        return ["Solo el juez puede aprobar o rechazar un hallazgo: la decisión es indelegable."]
    h = db.q1("SELECT h.*, c.numero_expediente, m.oc_corpus_id FROM hallazgos h JOIN causas c ON c.id=h.causa_id "
              "JOIN mapeo_ids m ON m.causa_id=c.id WHERE h.id=%s", (hallazgo_id,))
    db.q("UPDATE hallazgos SET decision=%s, comentario=%s, decidido_por=%s, decidido_en=now() WHERE id=%s",
         (decision, comentario, usuario, hallazgo_id))
    try:
        hilo = oc.crear_hilo(h["oc_corpus_id"], f"Decisión del juez — hallazgo #{hallazgo_id}",
                             f"**{decision}** por el juez en el Portal Lucern.\n\n> {h['respuesta'][:600]}\n\n"
                             f"Comentario: {comentario or 'sin comentario'}")
        db.q("UPDATE hallazgos SET oc_thread_id=%s WHERE id=%s", (hilo, hallazgo_id))
    except OpenContractsError as e:
        hilo = None
        db.bitacora("No se pudo publicar la decisión en Discussions", "OpenContracts", usuario, rol, h["numero_expediente"],
                    {"error": str(e)}, "ERROR")
    db.bitacora(f"Hallazgo {decision.lower()} por el juez", "Portal → OpenContracts (Discussions)", usuario, rol,
                h["numero_expediente"], {"hallazgo": hallazgo_id, "comentario": comentario, "hilo_oc": hilo})
    return []
