"""Lógica de integración del Portal Único sin base de datos propia.

Orquesta directamente AppFlowy Cloud (API REST) y OpenContracts 3.1.1 (API GraphQL)
usando exclusivamente sus bases de datos nativas.
"""
import os
import threading
import time
from datetime import date, datetime, timezone

from .almacen import (CAMPOS_BITACORA, CAMPOS_HALLAZGOS, CAMPOS_USUARIOS,
                      parse_fecha, parse_fechahora, store)
from .appflowy import AppFlowy, AppFlowyError, ESPACIO, doc
from .opencontracts import OpenContracts, OpenContractsError
from .validaciones import (ESTADOS, ESTADOS_OFICIO, ESTADOS_TAREA, MATERIAS,
                           PATRON_EXPEDIENTE, PROCEDIMIENTOS, RESPONSABLES,
                           TIPOS_CRITERIO, TIPOS_ESCRITO, TIPOS_EVENTO,
                           validar_causa)

af = AppFlowy()
oc = OpenContracts()

_cfg_lock = threading.RLock()
_cfg: dict | None = None

CAMPOS_CAUSAS = [
    ("Fecha de vencimiento", 2, None),
    ("Demandante", 0, None), ("Demandado", 0, None),
    ("Materia", 3, MATERIAS), ("Procedimiento", 3, PROCEDIMIENTOS),
    ("Fecha de ingreso", 2, None), ("Estado procesal", 3, ESTADOS), ("Tipo de evento", 3, TIPOS_EVENTO),
    ("Responsable", 3, RESPONSABLES), ("Estado de oficio", 3, ESTADOS_OFICIO),
    ("Expediente digital (OpenContracts)", 6, None),
]
CAMPOS_TAREAS = [
    ("Expediente", 0, None), ("Responsable", 3, RESPONSABLES), ("Fecha límite", 2, None),
    ("Directrices del juez", 0, None), ("Estado de la tarea", 3, ESTADOS_TAREA),
]
CAMPOS_CRITERIOS = [
    ("Materia", 3, MATERIAS), ("Procedimiento", 3, PROCEDIMIENTOS), ("Tipo", 3, TIPOS_CRITERIO),
    ("Fuente", 0, None), ("Expediente de origen", 0, None), ("Fecha", 2, None),
]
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

COLUMNAS_EXTRACCION = [
    ("Demandante", "¿Quién es la parte demandante? Indique nombre completo e identificación."),
    ("Demandado", "¿Quién es la parte demandada? Indique nombre completo e identificación."),
    ("Fecha de la demanda", "¿En qué fecha se presentó o se fechó el libelo de demanda? Responda en formato DD/MM/AAAA."),
    ("Pretensión principal", "¿Cuál es la pretensión principal del demandante y su monto, si lo hay?"),
]


def ahora():
    return datetime.now(timezone.utc)


def _campo_primario(ws, dbid):
    return next(f["name"] for f in af.campos(ws, dbid) if f["is_primary"])


def _sel(v):
    if isinstance(v, list):
        return v[0] if v else None
    return v or None


# ======================= APROVISIONAMIENTO =======================
def aprovisionar(usuario="sistema"):
    """Descubre o crea la estructura de trabajo del tribunal en AppFlowy y OpenContracts."""
    global _cfg
    with _cfg_lock:
        ws = af.workspace_id()
        raiz = af.carpeta(ws, depth=3)
        general = af.buscar_hijo(raiz, "General")
        for pag in (general or {}).get("children", []):
            if pag["name"] in ("Getting started", "To-dos"):
                af.a_papelera(ws, pag["view_id"])
        espacio = af.buscar_hijo(raiz, ESPACIO)
        esp_id = espacio["view_id"] if espacio else af.crear_espacio(ws, ESPACIO)
        nodo = af.carpeta(ws, root=esp_id, depth=3)
        c = {"af_workspace_id": ws, "af_espacio_id": esp_id}

        def asegurar_db(padre_nodo, padre_id, nombre, layout, campos, vista_inicial, vistas=()):
            n = af.buscar_hijo(padre_nodo, nombre)
            if n:
                vid, dbid = n["view_id"], n["extra"]["database_id"]
            else:
                r = af.crear_pagina(ws, padre_id, layout, nombre)
                vid, dbid = r["view_id"], r["database_id"]
            hijos = af.carpeta(ws, root=vid, depth=1).get("children", [])
            nombres = {h["name"] for h in hijos}
            for h in hijos:
                if h["name"] in ("Grid", "Board", "Calendar"):
                    af.renombrar(ws, h["view_id"], vista_inicial)
                    nombres.add(vista_inicial)
            for nombre_vista, lay in vistas:
                if nombre_vista not in nombres:
                    af.agregar_vista(ws, vid, lay, nombre_vista, dbid)
            existentes = {f["name"] for f in af.campos(ws, dbid)}
            for nombre_campo, tipo, opciones in campos:
                if nombre_campo not in existentes:
                    to = TIPO_FECHA if tipo == 2 else TIPO_USD if tipo == 1 else None
                    af.agregar_campo(ws, dbid, nombre_campo, tipo, opciones=opciones, type_option=to)
            return vid, dbid

        c["af_causas_view"], c["af_causas_db"] = asegurar_db(
            nodo, esp_id, "Causas", 1, CAMPOS_CAUSAS, "Listado general",
            vistas=[("Calendario judicial", 3), ("Consulta parametrizada", 1), ("Oficios pendientes", 1)],
        )
        c["af_tareas_view"], c["af_tareas_db"] = asegurar_db(
            nodo, esp_id, "Tablero de tareas del despacho", 2, CAMPOS_TAREAS, "Tablero Kanban",
            vistas=[("Lista de tareas", 1)],
        )
        c["af_criterios_view"], c["af_criterios_db"] = asegurar_db(
            nodo, esp_id, "Criterios jurídicos y notas", 1, CAMPOS_CRITERIOS, "Criterios por materia",
        )

        # Criterios iniciales del despacho
        dbc = c["af_criterios_db"]
        prim_c = _campo_primario(ws, dbc)
        if not any((f["cells"].get(prim_c) or "").strip() for f in af.filas(ws, dbc)):
            for titulo, mat, proc, tipo, texto in CRITERIOS_INICIALES:
                af.upsert_fila(ws, dbc, f"criterio|{titulo}", {
                    prim_c: titulo, "Materia": mat, "Procedimiento": proc, "Tipo": tipo,
                    "Fuente": "Despacho", "Fecha": "2026-11-20",
                }, documento=texto)

        # Repositorio de modelos y carpeta de borradores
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
        c["af_borradores_id"] = borr["view_id"] if borr else af.crear_pagina(ws, esp_id, 0, "Borradores por causa", doc(
            ("h1", "Borradores por causa"),
            ("p", "Documentos generados por el Portal Lucern a partir de los modelos base."),
        ))["view_id"]
        c["af_repositorio_id"] = repo_id
        c["af_modelos"] = modelos

        # Carpeta de administración del sistema en AppFlowy (usuarios, hallazgos y bitácora)
        admin = af.buscar_hijo(nodo, "Administración del sistema")
        admin_id = admin["view_id"] if admin else af.crear_pagina(ws, esp_id, 0, "Administración del sistema", doc(
            ("h1", "Administración del sistema Lucern"),
            ("p", "Registros internos gestionados por el Portal Único sobre la base de datos nativa de AppFlowy Cloud."),
        ))["view_id"]
        nodo_admin = af.carpeta(ws, root=admin_id, depth=2)
        c["af_admin_id"] = admin_id
        c["af_usuarios_view"], c["af_usuarios_db"] = asegurar_db(
            nodo_admin, admin_id, "Usuarios del despacho", 1, CAMPOS_USUARIOS, "Usuarios",
        )
        c["af_hallazgos_view"], c["af_hallazgos_db"] = asegurar_db(
            nodo_admin, admin_id, "Hallazgos de IA", 1, CAMPOS_HALLAZGOS, "Hallazgos",
        )
        c["af_bitacora_view"], c["af_bitacora_db"] = asegurar_db(
            nodo_admin, admin_id, "Bitácora de auditoría", 1, CAMPOS_BITACORA, "Registro",
        )

        # OpenContracts: labelset y corpus de jurisprudencia
        ls_id, etiquetas = oc.asegurar_labelset()
        c["oc_labelset_id"] = ls_id
        c["oc_etiquetas"] = etiquetas
        juris = oc.buscar_corpus("Jurisprudencia y normativas")
        if juris:
            c["oc_juris_id"] = juris[0]["id"]
        else:
            c["oc_juris_id"] = oc.crear_corpus(
                "Jurisprudencia y normativas",
                "Código Civil, Código de Procedimiento Civil y criterios de consulta del despacho.",
                ls_id,
            )

        _cfg = c
        store.configurar(af, ws, c["af_usuarios_db"], c["af_hallazgos_db"], c["af_bitacora_db"])
        store.bitacora("Estructura de trabajo verificada", "AppFlowy + OpenContracts", usuario)
        return c


def cfg():
    global _cfg
    if _cfg is None or not store.listo():
        return aprovisionar()
    return _cfg


def inicializar_al_arrancar():
    """Intenta conectar con AppFlowy y OpenContracts al arrancar el contenedor."""
    for _ in range(5):
        try:
            aprovisionar("sistema")
            return True
        except Exception:  # noqa: BLE001
            time.sleep(2)
    return False


# ======================= CAUSAS (AppFlowy + OpenContracts) =======================
def _celdas_causa(c, url_oc=None):
    fi = c["fecha_ingreso"]
    fv = c.get("fecha_vencimiento")
    celdas = {
        "Demandante": c["demandante"],
        "Demandado": c["demandado"],
        "Materia": c["materia"],
        "Procedimiento": c["procedimiento"],
        "Estado procesal": c["estado_procesal"],
        "Fecha de ingreso": fi.isoformat() if hasattr(fi, "isoformat") else str(fi),
        "Responsable": c.get("responsable") or "",
        "Estado de oficio": c.get("estado_oficio") or "Sin oficios",
        "Fecha de vencimiento": fv.isoformat() if hasattr(fv, "isoformat") else (str(fv) if fv else ""),
        "Tipo de evento": c.get("tipo_evento") or "",
    }
    if url_oc:
        celdas["Expediente digital (OpenContracts)"] = url_oc
    return celdas


def filas_appflowy_por_expediente():
    k = cfg()
    prim = _campo_primario(k["af_workspace_id"], k["af_causas_db"])
    res = {}
    for f in af.filas(k["af_workspace_id"], k["af_causas_db"]):
        exp = (f["cells"].get(prim) or "").strip().upper()
        if exp:
            res.setdefault(exp, []).append(f)
    return res, prim


def _corpora_por_expediente():
    corps = oc.buscar_corpus("Expediente ")
    res = {}
    for cor in corps:
        titulo = (cor.get("title") or "").strip()
        if titulo.upper().startswith("EXPEDIENTE "):
            exp = titulo[len("Expediente "):].strip().upper()
            res[exp] = cor
    return res


def cargar_causas(forzar=False):
    """Lee todas las causas en vivo desde AppFlowy y las vincula con sus corpus en OpenContracts."""
    if not forzar:
        en_cache = store.cache_get("causas_data", ttl=25.0)
        if en_cache is not None:
            return en_cache

    k = cfg()
    filas, _ = filas_appflowy_por_expediente()
    try:
        corpora = _corpora_por_expediente()
    except OpenContractsError:
        corpora = {}

    causas = []
    duplicados = []
    invalidas = []
    sin_corpus = []
    ts = ahora()

    for exp, lista in filas.items():
        if not PATRON_EXPEDIENTE.match(exp):
            invalidas.append(exp)
            continue
        if len(lista) > 1:
            duplicados.append(exp)
        f = lista[0]
        cel = f["cells"]
        cor = corpora.get(exp)
        if not cor:
            sin_corpus.append(exp)
            estado_sync = "pendiente OC"
        elif exp in duplicados:
            estado_sync = "duplicado"
        else:
            estado_sync = "sincronizada"

        causas.append({
            "id": exp,
            "causa_id": exp,
            "numero_expediente": exp,
            "demandante": (cel.get("Demandante") or "").strip(),
            "demandado": (cel.get("Demandado") or "").strip(),
            "materia": _sel(cel.get("Materia")) or "",
            "procedimiento": _sel(cel.get("Procedimiento")) or "",
            "estado_procesal": _sel(cel.get("Estado procesal")) or "Ingreso de libelo",
            "fecha_ingreso": parse_fecha(cel.get("Fecha de ingreso")),
            "fecha_vencimiento": parse_fecha(cel.get("Fecha de vencimiento")),
            "tipo_evento": _sel(cel.get("Tipo de evento")),
            "responsable": _sel(cel.get("Responsable")),
            "estado_oficio": _sel(cel.get("Estado de oficio")) or "Sin oficios",
            "af_workspace_id": k["af_workspace_id"],
            "af_database_id": k["af_causas_db"],
            "af_row_id": f["id"],
            "oc_corpus_id": cor["id"] if cor else None,
            "oc_corpus_slug": cor["slug"] if cor else None,
            "oc_creator_slug": (cor.get("creator") or {}).get("slug") if cor else None,
            "oc_extract_id": None,
            "estado_sync": estado_sync,
            "sincronizado_en": ts,
        })

    causas.sort(key=lambda c: c["numero_expediente"])
    paquete = {
        "causas": causas,
        "por_exp": {c["numero_expediente"]: c for c in causas},
        "duplicados": duplicados,
        "invalidas": invalidas,
        "nuevas_en_appflowy": sin_corpus,
    }
    return store.cache_set("causas_data", paquete)


def listar_causas(estado="", responsable="", ordenar_vencimiento=False):
    causas = list(cargar_causas()["causas"])
    if estado:
        causas = [c for c in causas if c["estado_procesal"] == estado]
    if responsable:
        causas = [c for c in causas if c["responsable"] == responsable]
    if ordenar_vencimiento:
        causas.sort(key=lambda c: (c["fecha_vencimiento"] is None, c["fecha_vencimiento"] or date.max, c["numero_expediente"]))
    return causas


def obtener_causa(exp):
    exp_u = (exp or "").strip().upper()
    c = cargar_causas()["por_exp"].get(exp_u)
    if not c:
        return None
    c = dict(c)
    if c.get("oc_corpus_id"):
        try:
            exts = oc.extracciones(c["oc_corpus_id"])
            if exts:
                c["oc_extract_id"] = exts[0]["id"]
        except OpenContractsError:
            pass
    return c


def registrar_causa(datos, usuario, rol, origen="portal"):
    """Valida y registra una causa directamente en AppFlowy y OpenContracts."""
    k = cfg()
    try:
        en_af, _ = filas_appflowy_por_expediente()
    except AppFlowyError:
        en_af = {}
    try:
        en_oc = _corpora_por_expediente()
    except OpenContractsError:
        en_oc = {}

    errores = validar_causa(
        datos,
        existe_en_puente=lambda e: e in en_oc and e in en_af,
        existe_en_appflowy=lambda e: origen == "portal" and e in en_af,
    )
    if errores:
        store.bitacora("Registro de causa rechazado por validación", "Portal", usuario, rol,
                       datos.get("numero_expediente"), {"errores": errores}, "RECHAZADO")
        return None, errores

    exp = datos["numero_expediente"]
    causa = {
        "id": exp,
        "numero_expediente": exp,
        "demandante": datos["demandante"].strip(),
        "demandado": datos["demandado"].strip(),
        "materia": datos["materia"],
        "procedimiento": datos["procedimiento"],
        "estado_procesal": datos.get("estado_procesal") or "Ingreso de libelo",
        "fecha_ingreso": datos["fecha_ingreso"],
        "fecha_vencimiento": datos.get("fecha_vencimiento") or None,
        "tipo_evento": datos.get("tipo_evento") or None,
        "responsable": datos.get("responsable") or None,
        "estado_oficio": datos.get("estado_oficio") or "Sin oficios",
    }

    try:
        if exp in en_oc:
            cor = en_oc[exp]
            corpus_id = cor["id"]
        else:
            corpus_id = oc.crear_corpus(
                f"Expediente {exp}",
                f"{causa['demandante']} contra {causa['demandado']} — {causa['materia']}",
                k["oc_labelset_id"],
            )
            cor = oc.corpus(corpus_id)
        url_oc = oc.url_corpus(cor["creator"]["slug"], cor["slug"])
        store.bitacora("Corpus del expediente creado", "OpenContracts", usuario, rol, exp, {"corpus_id": corpus_id})

        prim = _campo_primario(k["af_workspace_id"], k["af_causas_db"])
        fila = af.upsert_fila(
            k["af_workspace_id"], k["af_causas_db"], exp,
            {**_celdas_causa(causa, url_oc), prim: exp},
            documento=f"# {exp}\n{causa['demandante']} contra {causa['demandado']}\n\nMateria: {causa['materia']}. "
                      f"Registrada desde el Portal Lucern.",
        )
        store.bitacora("Fila de la causa guardada", "AppFlowy", usuario, rol, exp, {"row_id": fila})
        store.cache_invalidar("causas_data")
        return causa, []
    except (AppFlowyError, OpenContractsError) as e:
        store.bitacora("Error al registrar causa", "AppFlowy / OpenContracts", usuario, rol, exp, {"error": str(e)}, "ERROR")
        return None, [f"No se pudo completar el registro en las aplicaciones: {e}."]


def actualizar_causa(exp, cambios, usuario, rol):
    c = obtener_causa(exp)
    if not c:
        return ["La causa no existe."]
    permitidos = {"estado_procesal", "fecha_vencimiento", "tipo_evento", "responsable", "estado_oficio"}
    cambios = {k: v for k, v in cambios.items() if k in permitidos}
    if cambios.get("estado_procesal") and cambios["estado_procesal"] not in ESTADOS:
        return ["Estado procesal no válido."]
    if cambios.get("estado_oficio") and cambios["estado_oficio"] not in ESTADOS_OFICIO:
        return ["Estado de oficio no válido."]
    if cambios.get("fecha_vencimiento") and c.get("fecha_ingreso") and str(cambios["fecha_vencimiento"]) < str(c["fecha_ingreso"]):
        return ["La fecha de vencimiento no puede ser anterior al ingreso."]
    if not cambios.get("fecha_vencimiento"):
        cambios["fecha_vencimiento"] = None
        cambios["tipo_evento"] = None
    elif cambios.get("tipo_evento") not in TIPOS_EVENTO:
        return ["Indique el tipo de evento de la fecha de vencimiento."]

    c2 = {**c, **cambios}
    try:
        af.upsert_fila(c["af_workspace_id"], c["af_database_id"], c["numero_expediente"], _celdas_causa(c2))
        store.cache_invalidar("causas_data")
        store.bitacora("Causa actualizada en AppFlowy", "Portal → AppFlowy", usuario, rol, c["numero_expediente"],
                       {"antes": {k: str(c.get(k)) for k in cambios}, "despues": {k: str(v) for k, v in cambios.items()}})
    except AppFlowyError as e:
        store.bitacora("Error al actualizar causa en AppFlowy", "AppFlowy", usuario, rol, c["numero_expediente"], {"error": str(e)}, "ERROR")
        return [f"AppFlowy no respondió: {e}"]
    return []


# ======================= SINCRONIZACION =======================
def sincronizar(usuario="sincronizador", rol=None):
    """Refresca el estado en vivo desde AppFlowy y OpenContracts y detecta alertas."""
    store.cache_invalidar()
    paq = cargar_causas(forzar=True)
    docs_total = 0
    for c in paq["causas"]:
        if c.get("oc_corpus_id"):
            try:
                cor = oc.corpus(c["oc_corpus_id"])
                docs_total += sum(
                    1 for e in cor["documents"]["edges"]
                    if not (e["node"].get("title") or "").upper().endswith(".CAML")
                )
            except OpenContractsError:
                pass
    resumen = {
        "actualizadas": len(paq["causas"]),
        "nuevas_en_appflowy": paq["nuevas_en_appflowy"],
        "duplicados": paq["duplicados"],
        "invalidas": paq["invalidas"],
        "documentos_oc": docs_total,
    }
    if resumen["nuevas_en_appflowy"] or resumen["duplicados"] or resumen["invalidas"]:
        store.bitacora("Alertas de sincronización", "AppFlowy ↔ OpenContracts", usuario, rol, None, resumen, "ALERTA")
    store.ultima_sync = {"fecha": ahora().isoformat(), "resumen": resumen}
    return resumen


def incorporar_desde_appflowy(exp, usuario, rol):
    """Valida una causa creada directamente en AppFlowy y le crea su corpus digital en OpenContracts."""
    filas, _ = filas_appflowy_por_expediente()
    if exp not in filas:
        return None, ["La causa ya no está en AppFlowy."]
    cel = filas[exp][0]["cells"]
    fi = parse_fecha(cel.get("Fecha de ingreso"))
    fv = parse_fecha(cel.get("Fecha de vencimiento"))
    datos = {
        "numero_expediente": exp,
        "demandante": cel.get("Demandante") or "",
        "demandado": cel.get("Demandado") or "",
        "materia": _sel(cel.get("Materia")) or "",
        "procedimiento": _sel(cel.get("Procedimiento")) or "",
        "estado_procesal": _sel(cel.get("Estado procesal")) or "Ingreso de libelo",
        "fecha_ingreso": fi.isoformat() if fi else "",
        "fecha_vencimiento": fv.isoformat() if fv else None,
        "tipo_evento": _sel(cel.get("Tipo de evento")),
        "responsable": _sel(cel.get("Responsable")),
        "estado_oficio": _sel(cel.get("Estado de oficio")) or "Sin oficios",
    }
    return registrar_causa(datos, usuario, rol, origen="appflowy")


# ======================= DOCUMENTOS (OpenContracts) =======================
def listar_documentos(causa):
    if not causa or not causa.get("oc_corpus_id"):
        return []
    clave = f"docs:{causa['oc_corpus_id']}"
    en_cache = store.cache_get(clave, ttl=20.0)
    if en_cache is not None:
        return en_cache
    try:
        cor = oc.corpus(causa["oc_corpus_id"])
    except OpenContractsError:
        return []
    res = []
    for e in cor.get("documents", {}).get("edges", []):
        n = e["node"]
        if (n.get("title") or "").upper().endswith(".CAML"):
            continue
        desc = n.get("description") or ""
        tipo = desc.split(" — ")[0].strip() if " — " in desc else "Escrito"
        res.append({
            "id": n["id"],
            "tipo_escrito": tipo if tipo in TIPOS_ESCRITO else "Escrito",
            "titulo": n.get("title") or "Sin título",
            "oc_document_id": n["id"],
            "oc_document_slug": n.get("slug"),
            "subido_por": "OpenContracts",
            "subido_en": parse_fechahora(n.get("created")),
        })
    res.sort(key=lambda d: d.get("subido_en") or datetime.min.replace(tzinfo=timezone.utc))
    return store.cache_set(clave, res)


def subir_escrito(exp, tipo, titulo, nombre_archivo, contenido, usuario, rol):
    if tipo not in TIPOS_ESCRITO:
        return ["Tipo de escrito no válido."]
    if not contenido.startswith(b"%PDF"):
        return ["El archivo debe ser un PDF."]
    k = cfg()
    c = obtener_causa(exp)
    if not c or not c.get("oc_corpus_id"):
        return ["La causa no tiene expediente digital en OpenContracts."]
    try:
        d = oc.subir_documento(
            c["oc_corpus_id"], nombre_archivo, contenido, titulo,
            f"{tipo} — expediente {c['numero_expediente']}",
        )
        oc.etiquetar_tipo(c["oc_corpus_id"], d["id"], k["oc_etiquetas"][tipo])
    except OpenContractsError as e:
        store.bitacora("Error al subir escrito", "OpenContracts", usuario, rol, c["numero_expediente"], {"error": str(e)}, "ERROR")
        return [f"OpenContracts no aceptó el documento: {e}"]
    store.cache_invalidar(f"docs:{c['oc_corpus_id']}")
    store.bitacora(f"Escrito indexado como «{tipo}»", "OpenContracts", usuario, rol, c["numero_expediente"],
                   {"documento": titulo, "oc_document_id": d["id"]})
    return []


def subir_normativa(titulo, nombre_archivo, contenido, usuario="sistema"):
    k = cfg()
    d = oc.subir_documento(k["oc_juris_id"], nombre_archivo, contenido, titulo, "Normativa de consulta")
    store.bitacora("Normativa cargada en el corpus de consulta", "OpenContracts", usuario, detalle={"documento": titulo})
    return d


# ======================= BORRADORES Y TAREAS (AppFlowy) =======================
def listar_borradores(causa):
    k = cfg()
    clave = "af_borradores"
    hijos = store.cache_get(clave, ttl=20.0)
    if hijos is None:
        try:
            nodo = af.carpeta(k["af_workspace_id"], root=k["af_borradores_id"], depth=2)
            hijos = nodo.get("children", [])
        except AppFlowyError:
            hijos = []
        store.cache_set(clave, hijos)
    exp = causa["numero_expediente"]
    res = []
    for h in hijos:
        nombre = h.get("name") or ""
        if exp in nombre.upper():
            partes = [p.strip() for p in nombre.split("·")]
            modelo = partes[1] if len(partes) >= 3 else nombre
            res.append({
                "modelo": modelo,
                "af_view_id": h["view_id"],
                "creado_por": "AppFlowy",
                "creado_en": None,
            })
    return res


def generar_borrador(exp, modelo, usuario, rol):
    k = cfg()
    c = obtener_causa(exp)
    if not c:
        return None, ["La causa no existe."]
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
            nuevo = {"view_id": af.crear_pagina(ws, k["af_borradores_id"], 0, nombre, MODELOS[modelo])["view_id"]}
        af.agregar_bloques(ws, nuevo["view_id"], [
            {"type": "callout", "data": {"delta": [{"insert": f"Datos de la causa (desde el Portal Lucern): expediente {c['numero_expediente']} · "
                                                              f"actora {c['demandante']} · demandada {c['demandado']} · "
                                                              f"materia {c['materia']} · procedimiento {c['procedimiento']}."}],
                                         "icon": "⚖️"}}])
    except AppFlowyError as e:
        store.bitacora("Error al generar borrador", "AppFlowy", usuario, rol, c["numero_expediente"], {"error": str(e)}, "ERROR")
        return None, [str(e)]
    store.cache_invalidar("af_borradores")
    store.bitacora(f"Borrador generado desde «{modelo}» (el modelo original no se modifica)", "AppFlowy", usuario, rol,
                   c["numero_expediente"], {"view_id": nuevo["view_id"]})
    return nuevo["view_id"], []


def listar_tareas(causa):
    k = cfg()
    clave = "af_tareas"
    filas = store.cache_get(clave, ttl=20.0)
    if filas is None:
        try:
            prim = _campo_primario(k["af_workspace_id"], k["af_tareas_db"])
            filas = [(prim, f) for f in af.filas(k["af_workspace_id"], k["af_tareas_db"])]
        except AppFlowyError:
            filas = []
        store.cache_set(clave, filas)
    exp = causa["numero_expediente"]
    res = []
    for prim, f in filas:
        cel = f.get("cells") or {}
        if (cel.get("Expediente") or "").strip().upper() != exp:
            continue
        res.append({
            "titulo": (cel.get(prim) or "").strip() or "Tarea sin título",
            "responsable": _sel(cel.get("Responsable")) or "—",
            "directrices": cel.get("Directrices del juez") or "",
            "fecha_limite": parse_fecha(cel.get("Fecha límite")),
            "estado": _sel(cel.get("Estado de la tarea")) or ESTADOS_TAREA[0],
            "af_row_id": f["id"],
        })
    return res


def _opcion_inicial_tablero(ws, dbt, col):
    for f in af.campos(ws, dbt):
        if f["name"] == col:
            ops = (f.get("type_option") or {}).get("content", {}).get("options", [])
            return ops[0]["name"] if ops else ""
    return ""


def asignar_tarea(exp, titulo, responsable, directrices, fecha_limite, usuario, rol):
    k = cfg()
    c = obtener_causa(exp)
    if not c:
        return ["La causa no existe."]
    if not titulo.strip() or responsable not in RESPONSABLES:
        return ["La tarea necesita un título y un responsable válido."]
    ws, dbt = k["af_workspace_id"], k["af_tareas_db"]
    prim = _campo_primario(ws, dbt)
    celdas = {
        prim: titulo.strip(),
        "Expediente": c["numero_expediente"],
        "Responsable": responsable,
        "Directrices del juez": directrices or "",
        "Estado de la tarea": ESTADOS_TAREA[0],
    }
    if fecha_limite:
        celdas["Fecha límite"] = str(fecha_limite)
    estado_col = next((f["name"] for f in af.campos(ws, dbt) if f["field_type_id"] == 3 and f["name"] not in
                       ("Responsable", "Estado de la tarea")), None)
    if estado_col:
        celdas[estado_col] = _opcion_inicial_tablero(ws, dbt, estado_col)
    pasos = "\n".join(f"- [ ] {p.strip()}" for p in (directrices or "").split(";") if p.strip())
    try:
        fila = af.upsert_fila(
            ws, dbt, f"{c['numero_expediente']}|{titulo.strip()}", celdas,
            documento=f"# Directrices del juez\n{pasos or 'Sin directrices.'}\n\n"
                      f"Retroalimentación del {date.today():%d/%m/%Y}: pendiente.",
        )
    except AppFlowyError as e:
        return [str(e)]
    store.cache_invalidar("af_tareas")
    store.bitacora(f"Tarea asignada a {responsable}", "AppFlowy (tablero)", usuario, rol, c["numero_expediente"],
                   {"tarea": titulo, "row_id": fila})
    return []


def cerrar_causa(exp, criterio, usuario, rol):
    k = cfg()
    c = obtener_causa(exp)
    if not c:
        return ["La causa no existe."]
    errores = actualizar_causa(
        exp,
        {"estado_procesal": "Cierre", "fecha_vencimiento": None, "responsable": "Secretaría", "estado_oficio": c["estado_oficio"]},
        usuario, rol,
    )
    if errores:
        return errores
    if criterio.strip():
        ws, dbc = k["af_workspace_id"], k["af_criterios_db"]
        prim = _campo_primario(ws, dbc)
        af.upsert_fila(
            ws, dbc, f"criterio|{c['numero_expediente']}",
            {prim: criterio.strip()[:180], "Materia": c["materia"], "Procedimiento": c["procedimiento"],
             "Tipo": "Criterio reiterado", "Fuente": "Sentencia del despacho",
             "Expediente de origen": c["numero_expediente"], "Fecha": str(date.today())},
            documento=criterio.strip(),
        )
        store.bitacora("Criterio jurídico resguardado", "AppFlowy (criterios)", usuario, rol, c["numero_expediente"],
                       {"criterio": criterio.strip()[:300]})
    store.bitacora("Causa cerrada: sentencia publicada y estado «Cierre»", "Portal → AppFlowy", usuario, rol, c["numero_expediente"])
    return []


# ======================= HALLAZGOS DE IA (OpenContracts + AppFlowy) =======================
def importar_hallazgos(exp, usuario, rol):
    c = obtener_causa(exp)
    if not c or not c.get("oc_corpus_id"):
        return 0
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
                h = store.agregar_hallazgo(c["numero_expediente"], pregunta, msg["content"], fuentes,
                                           oc_message_id=msg["id"], oc_conversation_id=conv["id"])
                if h:
                    nuevos += 1
    store.bitacora("Respuestas de IA importadas para revisión del juez", "OpenContracts → AppFlowy", usuario, rol,
                   c["numero_expediente"], {"nuevas": nuevos})
    return nuevos


def preparar_extraccion(exp, usuario, rol, iniciar=False):
    c = obtener_causa(exp)
    if not c or not c.get("oc_corpus_id"):
        return None, ["La causa no tiene expediente digital en OpenContracts."]
    if c.get("oc_extract_id"):
        return c["oc_extract_id"], []
    docs = [e["node"]["id"] for e in oc.corpus(c["oc_corpus_id"])["documents"]["edges"]
            if not (e["node"].get("title") or "").upper().endswith(".CAML")]
    ex_id = oc.crear_extraccion(c["oc_corpus_id"], f"Datos clave de expedientes — {c['numero_expediente']}",
                                COLUMNAS_EXTRACCION, docs, iniciar=iniciar)
    store.bitacora("Extracción de datos clave preparada", "Portal → OpenContracts", usuario, rol,
                   c["numero_expediente"], {"extract": ex_id, "documentos": len(docs), "iniciada": iniciar})
    return ex_id, []


def registrar_hallazgo_manual(exp, texto, fuente, usuario, rol):
    c = obtener_causa(exp)
    if not c:
        return
    store.agregar_hallazgo(c["numero_expediente"], "Hallazgo registrado por el despacho", texto,
                           [{"cita": fuente}] if fuente else [])
    store.bitacora("Hallazgo registrado para decisión del juez", "Portal → AppFlowy", usuario, rol,
                   c["numero_expediente"], {"texto": texto[:200]})


def decidir_hallazgo(hallazgo_id, decision, comentario, usuario, rol):
    if rol != "JUEZ":
        return ["Solo el juez puede aprobar o rechazar un hallazgo: la decisión es indelegable."]
    h = store.obtener_hallazgo(hallazgo_id)
    if not h:
        return ["El hallazgo indicado no existe."]
    c = obtener_causa(h["causa_id"])
    hilo = None
    if c and c.get("oc_corpus_id"):
        try:
            hilo = oc.crear_hilo(
                c["oc_corpus_id"], f"Decisión del juez — hallazgo {hallazgo_id}",
                f"**{decision}** por el juez en el Portal Lucern.\n\n> {h['respuesta'][:600]}\n\n"
                f"Comentario: {comentario or 'sin comentario'}",
            )
        except OpenContractsError as e:
            store.bitacora("No se pudo publicar la decisión en Discussions", "OpenContracts", usuario, rol,
                           h["numero_expediente"], {"error": str(e)}, "ERROR")
    store.actualizar_hallazgo(hallazgo_id, decision, comentario, usuario, oc_thread_id=hilo)
    store.bitacora(f"Hallazgo {decision.lower()} por el juez", "Portal → OpenContracts (Discussions)", usuario, rol,
                   h["numero_expediente"], {"hallazgo": hallazgo_id, "comentario": comentario, "hilo_oc": hilo})
    return []
