"""Reglas de negocio que el Portal impone y que AppFlowy y OpenContracts no traen."""
import re
from datetime import date, timedelta

PATRON_EXPEDIENTE = re.compile(r"^[A-Z]{2}\d{2}-[A-Z]-\d{4}-\d{6}$")

MATERIAS = ["Cobro de dólares", "Cobro de bolívares", "Resolución de contrato", "Cumplimiento de contrato",
            "Daños y perjuicios", "Partición", "Desalojo"]
PROCEDIMIENTOS = ["Ordinario", "Oral", "Intimación", "Breve"]
ESTADOS = ["Admisión", "Citación", "Contestación", "Pruebas", "Informes", "Sentencia", "Sentencia publicada", "Ejecución"]
RESPONSABLES = ["Juez", "Secretaría", "Asistente 1", "Asistente 2"]
TIPOS_ESCRITO = ["Libelo", "Auto", "Contestación", "Pruebas", "Sentencia"]
ESTADOS_TAREA = ["Por hacer", "En curso", "En revisión del juez", "Aprobada"]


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
                          ("procedimiento", "Procedimiento"), ("fecha_admision", "Fecha de admisión")]:
        if not str(datos.get(campo) or "").strip():
            errores.append(f"El campo «{nombre}» es obligatorio.")

    if datos.get("demandante") and datos.get("demandado") and \
            datos["demandante"].strip().lower() == datos["demandado"].strip().lower():
        errores.append("El demandante y el demandado no pueden ser la misma persona.")

    if datos.get("materia") and datos["materia"] not in MATERIAS:
        errores.append("La materia no está en la lista del tribunal.")
    if datos.get("procedimiento") and datos["procedimiento"] not in PROCEDIMIENTOS:
        errores.append("El procedimiento no está en la lista del tribunal.")

    fa = _fecha(datos.get("fecha_admision"))
    if datos.get("fecha_admision") and not fa:
        errores.append("La fecha de admisión no es válida.")
    if fa:
        if fa > date.today():
            errores.append("La fecha de admisión no puede ser posterior a hoy.")
        if PATRON_EXPEDIENTE.match(exp) and int(exp.split("-")[2]) != fa.year:
            errores.append(f"El año del expediente ({exp.split('-')[2]}) no coincide con el año de admisión ({fa.year}).")
    pa = _fecha(datos.get("proxima_actuacion"))
    if fa and pa and pa < fa:
        errores.append("La próxima actuación no puede ser anterior a la admisión.")

    cuantia = str(datos.get("cuantia_usd") or "").replace(".", "").replace(",", ".").strip()
    if cuantia:
        try:
            if float(cuantia) < 0:
                errores.append("La cuantía no puede ser negativa.")
            datos["cuantia_usd"] = float(cuantia)
        except ValueError:
            errores.append("La cuantía debe ser un número (ejemplo: 25.000,00).")
    else:
        datos["cuantia_usd"] = None
    return errores


def _fecha(v):
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v))
    except (TypeError, ValueError):
        return None


def dias_de_despacho(hasta: date | None, desde: date | None = None) -> int | None:
    """Días hábiles (lunes a viernes) entre hoy y la fecha. Aproximación: no descuenta
    los días feriados ni los días sin despacho del calendario judicial."""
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
