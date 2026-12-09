"""Reglas de negocio que el Portal impone y que AppFlowy y OpenContracts no traen."""
import re
from datetime import date, timedelta

PATRON_EXPEDIENTE = re.compile(r"^[A-Z]{2}\d{2}-[A-Z]-\d{4}-\d{6}$")

# Valores tomados de la configuración evaluada en el SRS (Apéndice, Fig. A33 a A50).
MATERIAS = ["Civil", "Mercantil"]
PROCEDIMIENTOS = ["Ordinario", "Oral", "Intimación", "Breve"]
ESTADOS = ["Ingreso de libelo", "Admisión", "Citación", "Evacuación de pruebas", "Sentencia", "Cierre"]  # RF-AF-02
TIPOS_EVENTO = ["Vencimiento de lapso", "Audiencia", "Día de despacho", "Compromiso del juez"]  # RF-AF-03
ESTADOS_OFICIO = ["Pendiente de respuesta", "Respondido", "Sin oficios"]  # RF-AF-05
RESPONSABLES = ["Juez", "Secretaría", "Asistente", "Pasante"]  # RF-AF-06 y ACT-03
TIPOS_ESCRITO = ["Libelo", "Auto", "Contestación", "Pruebas", "Sentencia"]
ESTADOS_TAREA = ["Pendiente", "En redacción", "En revisión", "Con correcciones", "Finalizada"]  # RF-AF-08
TIPOS_CRITERIO = ["Criterio reiterado", "Nota colaborativa"]  # RF-AF-10


def normalizar_expediente(valor: str) -> str:
    return re.sub(r"\s+", "", (valor or "").upper())


def validar_causa(datos: dict, existe_en_puente, existe_en_appflowy) -> list[str]:
    """Devuelve la lista de errores en español. Vacía = la causa es válida."""
    errores = []
    exp = normalizar_expediente(datos.get("numero_expediente", ""))
    datos["numero_expediente"] = exp
    if not exp:
        errores.append("El número de expediente es obligatorio.")
    elif not PATRON_EXPEDIENTE.match(exp):
        errores.append("El número de expediente no tiene el formato del tribunal (ejemplo: AP11-V-2026-000842).")
    else:
        if existe_en_puente(exp):
            errores.append(f"Ya existe una causa con el expediente {exp}. El número de expediente debe ser único.")
        elif existe_en_appflowy(exp):
            errores.append(f"El expediente {exp} ya fue cargado directamente en AppFlowy. Use «Sincronizar» para incorporarlo y evitar el duplicado.")

    for campo, nombre in [("demandante", "Demandante"), ("demandado", "Demandado"), ("materia", "Materia"),
                          ("procedimiento", "Procedimiento"), ("fecha_ingreso", "Fecha de ingreso")]:
        if not str(datos.get(campo) or "").strip():
            errores.append(f"El campo «{nombre}» es obligatorio.")

    if datos.get("demandante") and datos.get("demandado") and \
            datos["demandante"].strip().lower() == datos["demandado"].strip().lower():
        errores.append("El demandante y el demandado no pueden ser la misma persona.")

    if datos.get("materia") and datos["materia"] not in MATERIAS:
        errores.append("La materia no está en la lista del tribunal.")
    if datos.get("procedimiento") and datos["procedimiento"] not in PROCEDIMIENTOS:
        errores.append("El procedimiento no está en la lista del tribunal.")

    fa = _fecha(datos.get("fecha_ingreso"))
    if datos.get("fecha_ingreso") and not fa:
        errores.append("La fecha de ingreso no es válida.")
    if fa:
        if fa > date.today():
            errores.append("La fecha de ingreso no puede ser posterior a hoy.")
        if PATRON_EXPEDIENTE.match(exp) and int(exp.split("-")[2]) != fa.year:
            errores.append(f"El año del expediente ({exp.split('-')[2]}) no coincide con el año de ingreso ({fa.year}).")
    fv = _fecha(datos.get("fecha_vencimiento"))
    if fa and fv and fv < fa:
        errores.append("La fecha de vencimiento no puede ser anterior al ingreso.")
    if fv and datos.get("tipo_evento") not in TIPOS_EVENTO:
        errores.append("Indique el tipo de evento de la fecha (vencimiento de lapso, audiencia, día de despacho o compromiso del juez).")
    if not fv:
        datos["tipo_evento"] = None
    if datos.get("estado_oficio") and datos["estado_oficio"] not in ESTADOS_OFICIO:
        errores.append("El estado del oficio no es válido.")
    datos["estado_oficio"] = datos.get("estado_oficio") or "Sin oficios"
    if datos.get("estado_procesal") and datos["estado_procesal"] not in ESTADOS:
        errores.append("El estado procesal no es válido.")
    return errores


def _fecha(v):
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v))
    except (TypeError, ValueError):
        return None


def dias_de_despacho(hasta: date | None, desde: date | None = None) -> int | None:
    """Días hábiles estimados (lunes a viernes) entre hoy y la fecha. Es una estimación: no descuenta
    los feriados ni los días sin despacho del calendario judicial, que se registran en el calendario
    de AppFlowy con el tipo de evento «Día de despacho»."""
    if not hasta:
        return None
    d = desde or date.today()
    signo = 1 if hasta >= d else -1
    a, b = (d, hasta) if signo == 1 else (hasta, d)
    n = 0
    cur = a
    while cur < b:
        cur += timedelta(days=1)
        if cur.weekday() < 5:
            n += 1
    return n * signo
