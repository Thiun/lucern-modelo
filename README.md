# Lucern: modelo funcional (Prisma)

Lucern integra dos aplicaciones de código abierto por medio de una página propia, el **Portal Único**:

| Componente | Papel en la solución | Dirección |
|---|---|---|
| **Portal Único Lucern** (FastAPI + PostgreSQL) | Componente de integración desarrollado por Prisma: inicio de sesión único, validaciones, base de datos puente con mapeo de IDs, bitácora y sincronización | http://localhost:4000 |
| **AppFlowy Cloud 0.22** (autoalojado) | Aplicación general: causas con 4 vistas, tablero Kanban, repositorio de modelos, borradores y criterios | http://localhost:8080 |
| **OpenContracts 3.1.1** (autoalojado) | Aplicación especializada: expediente digital por causa, etiquetas por tipo de escrito, indexación con Docling y chat de IA con fuentes | http://localhost:3000 (API en :8000) |

Todo se levanta con **un solo `docker compose`** (19 contenedores).

## 1. Requisitos

- **Docker Desktop** para Windows con WSL 2 (o Docker en Linux o macOS). En *Settings > Resources* asigne al menos **8 GB de RAM** (se recomiendan 12 GB).
- **Git** para Windows.
- Unos **30 GB libres** en disco. El analizador de PDF Docling ocupa unos 14 GB.
- Internet durante la instalación, y también para el chat de IA (Gemini).

## 2. Instalación (una sola vez)

1. Descomprima esta carpeta, por ejemplo en `C:\lucern-modelo`.
2. Abra Docker Desktop y espere a que diga *Engine running*.
3. Haga clic derecho en `instalar.ps1` y elija **Ejecutar con PowerShell**. Si Windows lo bloquea, abra PowerShell en la carpeta y escriba:
   ```
   powershell -ExecutionPolicy Bypass -File .\instalar.ps1
   ```
4. El script hace lo siguiente:
   - descarga OpenContracts v3.1.1 de GitHub;
   - construye y descarga las imágenes (la primera vez tarda entre 20 y 40 minutos);
   - restaura los datos de demostración;
   - abre el portal.

En Linux o macOS, ejecute `./instalar.sh`.

## 3. Uso diario

Doble clic en estos archivos de la carpeta (no hace falta habilitar scripts en Windows):

| Acción | Archivo |
|---|---|
| Encender (abre Docker Desktop si hace falta y luego el portal) | `Encender Lucern.cmd`. Tarda 1 o 2 minutos. |
| Apagar sin perder datos (también cierra Docker Desktop) | `Apagar Lucern.cmd` |
| Volver al estado inicial de la demo (después de ensayar) | `Reiniciar demo.cmd` |

Para tenerlos en el Escritorio, ejecute una vez `crear-accesos-directos.ps1` (clic derecho > Ejecutar con PowerShell); la instalación ya lo hace. En Linux o macOS: `docker compose up -d` y `docker compose stop`.

## 4. Usuarios

| Sistema | Usuario | Clave |
|---|---|---|
| Portal (juez) | `juez` | `lucern2026` |
| Portal (secretaría) | `secretaria` | `lucern2026` |
| Portal (asistente) | `asistente` | `lucern2026` |
| AppFlowy (cuenta del despacho) | `despacho@tribunal.lucern` | `Lucern2026!` |
| OpenContracts (cuenta del despacho) | `despacho` | `Lucern2026!` |
| OpenContracts (administración, :8000/admin) | `admin` | `LucernAdmin2026` |

Desde el portal no hace falta escribir las claves de AppFlowy ni de OpenContracts: los botones **AppFlowy ↗** y **OpenContracts ↗** entran con inicio de sesión único.

## 5. Activar el chat de IA (Gemini)

1. Cree una clave gratuita en https://aistudio.google.com/apikey.
2. Abra el archivo `.env` de esta carpeta y péguela en `GOOGLE_API_KEY=`.
3. Ejecute `docker compose up -d` para aplicar el cambio.

El modelo configurado es `gemini-3.1-flash-lite`, el mismo del Documento de Visión. Puede cambiarse en `LUCERN_LLM`.

Para probarlo: en OpenContracts, abra el corpus **Expediente AP11-V-2026-000842**, abra el chat y pregunte, por ejemplo:

> «Compara la dispositiva del borrador de sentencia con el libelo: ¿coinciden el nombre de la demandada y el monto adeudado?»

Luego, en el portal, use el botón **Traer respuestas de OpenContracts** dentro de la causa. Cada respuesta llega como hallazgo y el juez la aprueba o la rechaza.

## 6. Datos de demostración (casos ficticios)

- **6 causas** del Juzgado Tercero Civil, entre ellas **AP11-V-2026-000842** (*Inversiones Sol del Ávila, C.A. contra Constructora y Servicios El Samán, C.A.*, materia mercantil, cobro de USD 17.000).
- En OpenContracts, el expediente de la 000842 tiene **5 escritos**, ya etiquetados e indexados: libelo, auto de admisión, contestación, pruebas y borrador de sentencia.
- El borrador de sentencia tiene **3 errores sembrados** para que la IA o el juez los detecten:
  1. La dispositiva dice «Constructora **El Losada**» en lugar de «El Samán».
  2. Condena a pagar **USD 19.500** cuando el saldo es USD 17.000 (25.000 − 8.000).
  3. La narrativa llama «pago parcial» a los USD 8.000 que la motiva califica de «anticipo contractual».
- Corpus **Jurisprudencia y normativas**, con extractos del Código Civil y del CPC y una sentencia de referencia de la Sala de Casación Civil sobre congruencia del fallo y carga de la prueba (ficticia y marcada como tal, porque no se pudo descargar una sentencia del TSJ al preparar el modelo; puede sustituirse por la sentencia real usada en el SRS con **Cargar normativa** en el portal).
- En la causa 000842 queda preparada la extracción **Datos clave de expedientes** (Demandante, Demandado, Fecha de la demanda y Pretensión principal) sobre sus 5 escritos, como pide el SRS (RF-OC-10). El juez la abre con **Ver extracción de datos clave** en la ficha de la causa (o la prepara en otra causa con **Preparar extracción de datos clave**). Para llenarla hace falta la clave de Gemini en `.env`: en OpenContracts pulse **Start Extract**.
- En AppFlowy:
  - **Causas**: las 10 propiedades evaluadas en el SRS (N.º de expediente, Demandante, Demandado, Materia, Fecha de ingreso, Estado procesal, Fecha de vencimiento, Tipo de evento, Responsable y Estado de oficio) más Procedimiento y el enlace al expediente digital de OpenContracts; vistas *Listado general*, *Calendario judicial*, *Consulta parametrizada* y *Oficios pendientes*;
  - **Estados procesales** (RF-AF-02): Ingreso de libelo, Admisión, Citación, Evacuación de pruebas, Sentencia y Cierre;
  - **Tablero de tareas**: vista *Lista de tareas* y vista Kanban con 3 tareas y columnas Pendiente, En redacción, En revisión, Con correcciones y Finalizada (RF-AF-08); responsables Juez, Secretaría, Asistente y Pasante;
  - **Repositorio del tribunal**: 3 modelos;
  - **Borradores por causa**: 2 borradores generados;
  - **Criterios jurídicos y notas**: clasificados por materia, procedimiento y tipo (criterio reiterado o nota colaborativa).
- La configuración visual de AppFlowy (calendario por *Fecha de vencimiento*, filtros de *Consulta parametrizada* y *Oficios pendientes*, Kanban agrupado por *Estado de la tarea* y fechas DD/MM/AAAA) viene dentro del respaldo; AppFlowy no ofrece API para ajustarla.

Todos los nombres y números son ficticios.

## 7. Recorrido sugerido para la demo en vivo

1. Entre al portal como `secretaria` y registre una causa con un número repetido (`AP11-V-2026-000842`). La validación la rechaza. Registre luego una nueva, por ejemplo `AP11-V-2026-000905`. Se crea a la vez la fila en AppFlowy y el corpus en OpenContracts, y queda el mapeo de IDs.
2. Pulse **AppFlowy ↗** y muestre la causa nueva en las 4 vistas (en el calendario aparece en su fecha de vencimiento, con su tipo de evento). Cambie su *Estado procesal* en AppFlowy y luego pulse **Sincronizar** en la página de Inicio del portal: el cambio aparece en la tabla maestra y en la bitácora.
3. En la causa 000842, suba un escrito y muestre en **OpenContracts ↗** el documento etiquetado.
4. Genere un borrador desde un modelo y asigne una tarea. Muéstrelos en AppFlowy (*Borradores por causa* y el Kanban).
5. Si hay clave de Gemini, haga la pregunta del punto 5. Si no, registre el hallazgo a mano. Entre como `juez` y apruébelo.
6. Como `juez`, use **Publicar sentencia y cerrar**: la causa pasa a *Cierre* y el criterio queda en *Criterios jurídicos y notas* como criterio reiterado.
7. Muestre la **Bitácora** y la página **Integración**, con la tabla de mapeo de IDs.

## 8. Si algo falla

- **Los puntos de estado del portal están en rojo**: espere 2 minutos después de encender. Si sigue en rojo, ejecute `docker compose ps` y `docker compose restart <servicio>`.
- **Un escrito queda en «processing»**: la primera vez que se sube un PDF nuevo, Docling descarga sus modelos de OCR, lo que tarda unos minutos.
- **«JavaScript heap out of memory» al construir**: el instalador ya compila el frontend de OpenContracts solo y con 6 GB para Node. Si aun así falla, suba la memoria de Docker Desktop (Settings > Resources, 10–12 GB) y vuelva a ejecutar `instalar.ps1`, que retoma donde quedó.
- **Docker Desktop se cierra al abrir** («Inference manager… dockerInference»): ciérrelo, ejecute `wsl --shutdown`, borre la carpeta `%LOCALAPPDATA%\Docker\run`, ponga `"EnableDockerAI": false` en `%APPDATA%\Docker\settings-store.json` (guardado en UTF-8 sin BOM) y vuelva a abrirlo.
- **Puerto ocupado** (8080, 3000, 8000 o 4000): cierre el programa que lo usa, o cambie `NGINX_PORT` en `appflowy/.env`.
- **Empezar de cero sin datos**: ejecute `docker compose down -v`, luego `docker compose up -d`, y después `python datos/cargar_demo.py` (requiere `pip install requests`). Así se crea la estructura y se cargan los datos desde el portal. El estado restaurado del respaldo incluye además ajustes de vistas hechos en la interfaz de AppFlowy.

## 9. Estructura de la carpeta

```
docker-compose.yml      archivo único que incluye los tres compose
.env                    clave de Gemini y modelo de IA
appflowy/               AppFlowy Cloud (compose, nginx, almacenamiento S3 con SeaweedFS)
opencontracts/          OpenContracts 3.1.1 (compose y variables; el código se descarga en src/)
portal/                 Portal Único Lucern (código fuente, plantillas, páginas de SSO)
embedder/               servicio de embeddings compatible con OpenContracts (384 dimensiones)
datos/                  PDF del expediente y normativa, y script de carga por el portal
respaldo/               copia de los volúmenes con los datos de demostración
```

### Base de datos puente (portal)

Tablas: `causas` (tabla maestra, número de expediente único con formato validado; una fecha de vencimiento exige su tipo de evento), `mapeo_ids` (expediente ↔ fila de AppFlowy ↔ corpus de OpenContracts), `documentos`, `borradores`, `tareas`, `hallazgos`, `bitacora` y `usuarios`.

Para consultarla:

```
docker compose exec portal_db psql -U lucern lucern_puente
```
