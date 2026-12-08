# Lucern: modelo funcional (Prisma)

Lucern integra dos aplicaciones de código abierto por medio de una página propia, el **Portal Único**:

| Componente | Papel en la solución | Dirección |
|---|---|---|
| **Portal Único Lucern** (FastAPI + PostgreSQL) | Aplicación específica: inicio de sesión único, validaciones, base de datos puente con mapeo de IDs, bitácora y sincronización | http://localhost:4000 |
| **AppFlowy Cloud 0.22** (autoalojado) | Aplicación general: causas con 4 vistas, tablero Kanban, repositorio de modelos, borradores y criterios | http://localhost:8080 |
| **OpenContracts 3.1.1** (autoalojado) | Aplicación especializada: expediente digital por causa, etiquetas por tipo de escrito, indexación con Docling y chat de IA con fuentes | http://localhost:3000 (API en :8000) |

Todo se levanta con **un solo `docker compose`** (19 contenedores).

## 1. Requisitos

- **Docker Desktop** para Windows con WSL 2 (o Docker en Linux o macOS). En *Settings > Resources* asigne al menos **8 GB de RAM** (se recomiendan 12 GB).
- **Git** para Windows.
- Unos **30 GB libres** en disco. El analizador de PDF Docling ocupa unos 14 GB.
- Internet durante la instalación, y también para el chat de IA (Gemini).

## 2. Instalación (una sola vez)

1. Descargue el proyecto en una carpeta corta, por ejemplo `C:\lucern-modelo`:
   ```
   git clone https://github.com/Thiun/lucern-modelo.git C:\lucern-modelo
   cd C:\lucern-modelo
   ```
   (O use **Code > Download ZIP** en GitHub y descomprímalo en esa carpeta.)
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
5. Al terminar, espere 2 o 3 minutos antes de abrir AppFlowy u OpenContracts desde el portal: tardan en arrancar.

En Linux o macOS, ejecute `./instalar.sh`.

## 3. Uso diario

| Acción | Archivo |
|---|---|
| Encender | `iniciar.ps1`, o `docker compose up -d`. Responde en 1 o 2 minutos. |
| Apagar sin perder datos | `detener.ps1`, o `docker compose stop` |
| Volver al estado inicial de la demo (después de ensayar) | `reiniciar-demo.ps1` |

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

- **6 causas** del Juzgado Tercero Civil, entre ellas **AP11-V-2026-000842** (*Inversiones Sol del Ávila, C.A. contra Constructora y Servicios El Samán, C.A.*, cobro de USD 17.000).
- En OpenContracts, el expediente de la 000842 tiene **5 escritos**, ya etiquetados e indexados: libelo, auto de admisión, contestación, pruebas y borrador de sentencia.
- El borrador de sentencia tiene **3 errores sembrados** para que la IA o el juez los detecten:
  1. La dispositiva dice «Constructora **El Losada**» en lugar de «El Samán».
  2. Condena a pagar **USD 19.500** cuando el saldo es USD 17.000 (25.000 − 8.000).
  3. La narrativa llama «pago parcial» a los USD 8.000 que la motiva califica de «anticipo contractual».
- Corpus **Jurisprudencia y normativas**, con extractos del Código Civil y del CPC.
- En AppFlowy:
  - **Causas**: vistas *Listado general*, *Calendario judicial*, *Consulta parametrizada* y *Oficios pendientes*;
  - **Tablero de tareas**: vista Kanban con 2 tareas;
  - **Repositorio del tribunal**: 3 modelos;
  - **Borradores por causa**: 2 borradores generados.

Todos los nombres y números son ficticios.

## 7. Recorrido sugerido para la demo en vivo

1. Entre al portal como `secretaria` y registre una causa con un número repetido (`AP11-V-2026-000842`). La validación la rechaza. Registre luego una nueva, por ejemplo `AP11-V-2026-000905`. Se crea a la vez la fila en AppFlowy y el corpus en OpenContracts, y queda el mapeo de IDs.
2. Pulse **AppFlowy ↗** y muestre la causa nueva en las 4 vistas. Cambie su *Estado procesal* en AppFlowy y luego pulse **Sincronizar** en la página de Inicio del portal: el cambio aparece en la tabla maestra y en la bitácora.
3. En la causa 000842, suba un escrito y muestre en **OpenContracts ↗** el documento etiquetado.
4. Genere un borrador desde un modelo y asigne una tarea. Muéstrelos en AppFlowy (*Borradores por causa* y el Kanban).
5. Si hay clave de Gemini, haga la pregunta del punto 5. Si no, registre el hallazgo a mano. Entre como `juez` y apruébelo.
6. Como `juez`, use **Publicar sentencia y cerrar**: la causa pasa a *Sentencia publicada* y el criterio queda en *Criterios jurídicos y notas*.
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

Tablas: `causas` (tabla maestra, número de expediente único con formato validado), `mapeo_ids` (expediente ↔ fila de AppFlowy ↔ corpus de OpenContracts), `documentos`, `borradores`, `tareas`, `hallazgos`, `bitacora` y `usuarios`.

Para consultarla:

```
docker compose exec portal_db psql -U lucern lucern_puente
```
