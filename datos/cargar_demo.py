"""Carga los datos de demostración de Lucern USANDO EL PORTAL (como lo haría el despacho).

Uso:  python datos/cargar_demo.py            (con el modelo levantado en http://localhost:4000)
Requiere: Python 3 con la librería 'requests'  (pip install requests)
"""
import os, re, sys, time
import requests

B = os.environ.get("LUCERN_PORTAL", "http://localhost:4000")
AQUI = os.path.dirname(os.path.abspath(__file__))

# Valores alineados con la configuración evaluada en el SRS (materia Civil/Mercantil, seis etapas procesales,
# tipo de evento, estado de oficio y responsables Juez/Secretaría/Asistente/Pasante).
CAUSAS = [
    dict(numero_expediente="AP11-V-2026-000842", demandante="Inversiones Sol del Ávila, C.A.", demandado="Constructora y Servicios El Samán, C.A.",
         materia="Mercantil", procedimiento="Ordinario", estado_procesal="Sentencia", fecha_ingreso="2026-02-03",
         fecha_vencimiento="2026-12-16", tipo_evento="Vencimiento de lapso", responsable="Juez", estado_oficio="Pendiente de respuesta"),
    dict(numero_expediente="AP11-V-2026-000815", demandante="Bienes Raíces Altamira, C.A.", demandado="Distribuidora La Candelaria, C.A.",
         materia="Mercantil", procedimiento="Ordinario", estado_procesal="Evacuación de pruebas", fecha_ingreso="2026-01-26",
         fecha_vencimiento="2026-12-10", tipo_evento="Audiencia", responsable="Asistente", estado_oficio="Pendiente de respuesta"),
    dict(numero_expediente="AP11-M-2026-000731", demandante="Financiadora Caribe, C.A.", demandado="Comercial Los Próceres, C.A.",
         materia="Mercantil", procedimiento="Intimación", estado_procesal="Citación", fecha_ingreso="2026-03-03",
         fecha_vencimiento="2026-12-11", tipo_evento="Día de despacho", responsable="Secretaría", estado_oficio="Respondido"),
    dict(numero_expediente="AP11-V-2026-000799", demandante="María Elena Ruiz Torres", demandado="José Gregorio Ruiz Torres",
         materia="Civil", procedimiento="Ordinario", estado_procesal="Admisión", fecha_ingreso="2026-11-30",
         fecha_vencimiento="2026-12-14", tipo_evento="Vencimiento de lapso", responsable="Pasante", estado_oficio="Sin oficios"),
    dict(numero_expediente="AP11-V-2026-000867", demandante="Transporte Guaraira, C.A.", demandado="Aseguradora Tamanaco Sur, C.A.",
         materia="Civil", procedimiento="Ordinario", estado_procesal="Evacuación de pruebas", fecha_ingreso="2026-05-20",
         fecha_vencimiento="2026-12-18", tipo_evento="Compromiso del juez", responsable="Juez", estado_oficio="Sin oficios"),
    dict(numero_expediente="AP11-V-2026-000870", demandante="Inversiones Galipán 2020, C.A.", demandado="Luis Fernando Quintero Rivas",
         materia="Civil", procedimiento="Oral", estado_procesal="Ingreso de libelo", fecha_ingreso="2026-12-02",
         fecha_vencimiento="2026-12-11", tipo_evento="Vencimiento de lapso", responsable="Secretaría", estado_oficio="Sin oficios"),
]
ESCRITOS = [("Libelo", "Libelo de demanda", "01-Libelo-de-demanda.pdf"), ("Auto", "Auto de admisión", "02-Auto-de-admision.pdf"),
            ("Contestación", "Contestación de la demanda", "03-Contestacion-de-la-demanda.pdf"),
            ("Pruebas", "Escrito de promoción de pruebas", "04-Escrito-de-promocion-de-pruebas.pdf"),
            ("Sentencia", "Borrador de sentencia (revisión)", "05-Borrador-de-sentencia.pdf")]


def sesion(usuario):
    s = requests.Session()
    s.post(B + "/login", data={"usuario": usuario, "clave": "lucern2026"})
    return s


def resultado(r):
    m = re.findall(r'class="aviso">(.*?)</div>', r.text, re.S) + re.findall(r'class="errores">(.*?)</div>', r.text, re.S)
    return " | ".join(re.sub(r"<[^>]+>", " ", x).strip()[:300] for x in m) or f"HTTP {r.status_code}"


def id_causa(s, exp):
    m = re.search(r'href="/causas/(\d+)"><b>' + re.escape(exp), s.get(B + "/causas").text)
    return int(m.group(1)) if m else None


def main():
    for i in range(60):
        try:
            if all(requests.get(B + "/api/salud", timeout=5).json().values()):
                break
        except requests.RequestException:
            pass
        print("Esperando a que AppFlowy, OpenContracts y el portal estén listos…"); time.sleep(10)
    juez, sec = sesion("juez"), sesion("secretaria")
    print("1) Verificando estructura de trabajo:", resultado(juez.post(B + "/admin/aprovisionar")))
    for titulo, f in [("Código Civil de Venezuela (extracto: contratos y obligaciones)", "Codigo-Civil-extracto-obligaciones.pdf"),
                      ("Código de Procedimiento Civil (extracto)", "Codigo-de-Procedimiento-Civil-extracto.pdf"),
                      ("Sentencia de referencia (ficticia) de la Sala de Casación Civil: congruencia y carga de la prueba",
                       "Sentencia-ficticia-Sala-Casacion-Civil-congruencia-y-carga-de-la-prueba.pdf")]:
        with open(os.path.join(AQUI, "normativa", f), "rb") as fh:
            print("2) Normativa:", resultado(juez.post(B + "/admin/normativa", data={"titulo": titulo}, files={"archivo": (f, fh, "application/pdf")})))
    for c in CAUSAS:
        if id_causa(sec, c["numero_expediente"]):
            print("3) Ya existe", c["numero_expediente"]); continue
        print("3) Registrar", c["numero_expediente"], "→", resultado(sec.post(B + "/causas", data=c)))
    cid = id_causa(sec, "AP11-V-2026-000842")
    ya = sec.get(B + f"/causas/{cid}").text  # para no repetir pasos si el script se ejecuta dos veces
    if "Proyecto de sentencia AP11-V-2026-000842" in ya:
        print("La demostración ya estaba cargada. Solo se sincroniza.")
        print("7) Sincronización:", resultado(juez.post(B + "/sincronizar"))); return
    for tipo, titulo, f in ESCRITOS:
        with open(os.path.join(AQUI, "expediente", f), "rb") as fh:
            print("4) Escrito:", resultado(sec.post(B + f"/causas/{cid}/documentos", data={"tipo": tipo, "titulo": titulo},
                                                    files={"archivo": (f, fh, "application/pdf")})))
    print("5) Tarea:", resultado(juez.post(B + f"/causas/{cid}/tareas", data={
        "titulo": "Proyecto de sentencia AP11-V-2026-000842", "responsable": "Asistente", "fecha_limite": "2026-12-14",
        "directrices": "Verificar el nombre de la parte demandada en la dispositiva; Recalcular el saldo deudor (25.000 − 8.000); "
                       "Calificar el pago de USD 8.000 de la misma forma en narrativa y motiva; Citar arts. 1.264 y 1.354 CC"})))
    print("5) Tarea:", resultado(juez.post(B + f"/causas/{cid}/tareas", data={
        "titulo": "Ratificar oficio al banco (prueba de informes)", "responsable": "Secretaría", "fecha_limite": "2026-12-10",
        "directrices": "Verificar acuse de recibo; Agregar respuesta al expediente"})))
    c870 = id_causa(sec, "AP11-V-2026-000870")
    print("5) Tarea:", resultado(juez.post(B + f"/causas/{c870}/tareas", data={
        "titulo": "Redactar auto de admisión AP11-V-2026-000870", "responsable": "Pasante", "fecha_limite": "2026-12-11",
        "directrices": "Usar el modelo base del repositorio; Verificar la identificación de las partes"})))
    print("6) Borrador:", resultado(sec.post(B + f"/causas/{c870}/borrador", data={"modelo": "Auto de admisión"})))
    print("6) Borrador:", resultado(sec.post(B + f"/causas/{cid}/borrador", data={"modelo": "Sentencia definitiva (estructura art. 243 CPC)"})))
    r = juez.post(B + f"/causas/{cid}/extraccion", allow_redirects=False)
    print("6b) Extracción de datos clave preparada en OpenContracts:", r.headers.get("location", r.status_code))
    print("7) Sincronización:", resultado(juez.post(B + "/sincronizar")))
    print("\nListo. Abra http://localhost:4000 (usuario: juez / clave: lucern2026).")


if __name__ == "__main__":
    main()
