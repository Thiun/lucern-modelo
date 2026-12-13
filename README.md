<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="portal/app/static/logos/lucern-completo-fondo-negro.png">
    <source media="(prefers-color-scheme: light)" srcset="portal/app/static/logos/lucern-completo-fondo-blanco.png">
    <img alt="Lucern — Portal Único del despacho judicial" src="portal/app/static/logos/lucern-completo-fondo-blanco.png" width="380">
  </picture>
</p>

<h3 align="center">Portal Único del Despacho Judicial · Modelo Funcional (Prisma)</h3>

<p align="center">
  <em>Plataforma unificada de gestión procesal y análisis de expedientes con IA para jueces y despachos judiciales.</em>
</p>

---

**Lucern** integra dos aplicaciones de código abierto mediante una interfaz unificada y accesible —el **Portal Único**— diseñada bajo arquitectura **sin base de datos propia (stateless)**: toda la persistencia reside exclusivamente en las bases de datos nativas de **AppFlowy Cloud** y **OpenContracts**, orquestadas en tiempo real por API.

| Componente | Papel en la solución | Dirección |
|---|---|---|
| **Portal Único Lucern** (FastAPI, sin BD propia) | Orquestador desarrollado por Prisma: inicio de sesión único (SSO), validaciones de negocio, calendario judicial, gestión de usuarios, bitácora y sincronización por API | http://localhost:4000 |
| **AppFlowy Cloud 0.22** (autoalojado) | Aplicación general (API REST + GoTrue): causas con 4 vistas, tablero Kanban, repositorio de modelos, borradores, criterios y registros administrativos | http://localhost:8080 |
| **OpenContracts 3.1.1** (autoalojado) | Aplicación especializada (API GraphQL + JWT): expediente digital por causa, etiquetas por tipo de escrito, indexación con Docling, extracción y chat de IA con fuentes | http://localhost:3000 (API en :8000) |

Todo el entorno se levanta con **un solo `docker compose`** (18 contenedores, utilizando únicamente las 2 bases de datos nativas de AppFlowy y OpenContracts).

---

## Arquitectura e Interfaz

- **Sin tercera base de datos:** el Portal Único no crea ni mantiene una base de datos independiente. Vincula en vivo cada fila de `Causas` en AppFlowy con su corpus `Expediente <número>` en OpenContracts, y almacena usuarios, hallazgos y bitácora dentro de AppFlowy Cloud vía API REST.
- **Diseño centrado en usuarios judiciales:** concebido bajo los 5 principios de diseño de interfaces (**Simplicidad, Estructura, Consistencia, Tolerancia y Accesibilidad**), con tipografía de alta legibilidad (*Onest* + *JetBrains Mono*), semáforo estricto de 3 colores (rojo urgente, ámbar pendiente, verde resuelto), selectores de fecha 100 % en español (`DD/MM/AAAA`) con validación estricta y **Modo Claro / Modo Oscuro** persistente.

---

## 1. Requisitos

- **Docker Desktop** para Windows con WSL 2 (o Docker en Linux o macOS). En *Settings > Resources* asigne al menos **8 GB de RAM** (se recomiendan 12 GB).
- **Git** para Windows.
- Unos **30 GB libres** en disco. El analizador de PDF Docling ocupa unos 14 GB.
- Internet durante la instalación, y también para el chat de IA (Gemini).

---

## 2. Instalación (una sola vez)

1. Clone o descomprima este repositorio, por ejemplo en `C:\lucern-modelo`.
2. Abra Docker Desktop y espere a que diga *Engine running*.
3. Haga clic derecho en `instalar.ps1` y elija **Ejecutar con PowerShell**. Si Windows lo bloquea, abra PowerShell en la carpeta y escriba:
   ```powershell
   powershell -ExecutionPolicy Bypass -File .\instalar.ps1
   ```
4. El script hace lo siguiente:
   - descarga OpenContracts v3.1.1 de GitHub;
   - construye y descarga las imágenes (la primera vez tarda entre 20 y 40 minutos);
   - restaura los datos de demostración;
   - abre el portal en `http://localhost:4000`.

En Linux o macOS, ejecute `./instalar.sh`.

---

## 3. Uso diario

Doble clic en estos archivos de la carpeta (no hace falta habilitar scripts en Windows):

| Acción | Archivo |
|---|---|
| Encender (abre Docker Desktop si hace falta y luego el portal) | `Encender Lucern.cmd` (tarda 1 o 2 minutos) |
| Apagar sin perder datos (también cierra Docker Desktop) | `Apagar Lucern.cmd` |
| Volver al estado inicial de la demo (después de ensayar) | `Reiniciar demo.cmd` |

Para tenerlos en el Escritorio, ejecute una vez `crear-accesos-directos.ps1` (clic derecho > Ejecutar con PowerShell); la instalación ya lo hace. En Linux o macOS: `docker compose up -d` y `docker compose stop`.

---

## 4. Usuarios

| Sistema / Rol | Nombre completo | Correo | Usuario | Clave |
|---|---|---|---|---|
| Portal — **Juez** | Lúcia Elena Cardoso Mendoza | `luciacardoso@jueza.com` | `juez` | `lucern2026` |
| Portal — **Secretaría** | Carmen Teresa Salazar Rojas | `carmensalazar@secretaria.com` | `secretaria` | `lucern2026` |
| Portal — **Equipo del despacho** | Andrés José Paredes Vega | `andresparedes@asistente.com` | `asistente` | `lucern2026` |
| AppFlowy (cuenta del despacho) | Juzgado Tercero Civil | `despacho@tribunal.lucern` | `despacho@tribunal.lucern` | `Lucern2026!` |
| OpenContracts (cuenta del despacho) | Despacho | — | `despacho` | `Lucern2026!` |
| OpenContracts (admin, `:8000/admin`) | Administrador | — | `admin` | `LucernAdmin2026` |

> Desde el portal no hace falta escribir las claves de AppFlowy ni de OpenContracts: en la sección **Integración** (y dentro de cada ficha de causa) los botones **Abrir AppFlowy ↗** y **Abrir OpenContracts ↗** entran con inicio de sesión único (SSO). Desde **Configuración** cada usuario puede editar su nombre, correo y contraseña, y el rol **Juez** puede registrar nuevos integrantes del despacho.

---

## 5. Activar el chat de IA (Gemini)

1. Cree una clave gratuita en https://aistudio.google.com/apikey.
2. Abra el archivo `.env` de esta carpeta y péguela en `GOOGLE_API_KEY=`.
3. Ejecute `docker compose up -d` para aplicar el cambio.

El modelo configurado es `gemini-3.1-flash-lite`, el mismo del Documento de Visión. Puede cambiarse en `LUCERN_LLM`.

Para probarlo: en OpenContracts, abra el corpus **Expediente AP11-V-2026-000842**, abra el chat y pregunte, por ejemplo:

> «Compara la dispositiva del borrador de sentencia con el libelo: ¿coinciden el nombre de la demandada y el monto adeudado?»

Luego, en el portal, use el botón **Traer respuestas de OpenContracts** dentro de la causa. Cada respuesta llega como hallazgo y el juez la aprueba o la rechaza.

---

## 6. Datos de demostración (casos ficticios)

- **6 causas** del Juzgado Tercero Civil, entre ellas **AP11-V-2026-000842** (*Inversiones Sol del Ávila, C.A. contra Constructora y Servicios El Samán, C.A.*, materia mercantil, cobro de USD 17.000).
- En OpenContracts, el expediente de la `000842` tiene **5 escritos**, ya etiquetados e indexados: libelo, auto de admisión, contestación, pruebas y borrador de sentencia.
- El borrador de sentencia tiene **3 errores sembrados** para que la IA o el juez los detecten:
  1. La dispositiva dice «Constructora **El Losada**» en lugar de «El Samán».
  2. Condena a pagar **USD 19.500** cuando el saldo es USD 17.000 (25.000 − 8.000).
  3. La narrativa llama «pago parcial» a los USD 8.000 que la motiva califica de «anticipo contractual».
- Corpus **Jurisprudencia y normativas**, con extractos del Código Civil y del CPC y una sentencia de referencia de la Sala de Casación Civil sobre congruencia del fallo y carga de la prueba (ficticia y marcada como tal; puede sustituirse por una sentencia real con **Cargar en OpenContracts** desde la pestaña *Integración*).
- En la causa `000842` queda preparada la extracción **Datos clave de expedientes** (Demandante, Demandado, Fecha de la demanda y Pretensión principal) sobre sus 5 escritos (RF-OC-10). El juez la abre con **Ver extracción de datos clave** en la ficha de la causa.
- En AppFlowy:
  - **Causas**: las 10 propiedades evaluadas en el SRS más Procedimiento y el enlace al expediente digital de OpenContracts; vistas *Listado general*, *Calendario judicial*, *Consulta parametrizada* y *Oficios pendientes*.
  - **Estados procesales** (RF-AF-02): Ingreso de libelo, Admisión, Citación, Evacuación de pruebas, Sentencia y Cierre.
  - **Tablero de tareas**: vista *Lista de tareas* y vista Kanban con 3 tareas y columnas Pendiente, En redacción, En revisión, Con correcciones y Finalizada (RF-AF-08); responsables Juez, Secretaría, Asistente y Pasante.
  - **Repositorio del tribunal**: 3 modelos base.
  - **Borradores por causa**: 2 borradores generados.
  - **Criterios jurídicos y notas**: clasificados por materia, procedimiento y tipo (criterio reiterado o nota colaborativa).
  - **Administración del sistema**: tablas `Usuarios del despacho`, `Hallazgos de IA` y `Bitácora de auditoría` gestionadas por el portal vía API.

*Todos los nombres y números son ficticios.*

---

## 7. Recorrido sugerido para la demo en vivo

1. **Inicio de sesión y panel principal:** entre como `juez` (`Lúcia Cardoso`) y muestre el saludo personalizado con resumen de pendientes, el **Calendario judicial** interactivo en español, los próximos vencimientos y el cambio a **Modo oscuro**.
2. **Validación y registro de causa:** entre como `secretaria` e intente registrar un expediente repetido (`AP11-V-2026-000842`); la validación lo rechaza. Registre uno nuevo (por ejemplo `AP11-V-2026-000905`): se crea simultáneamente la fila en AppFlowy y el corpus digital en OpenContracts.
3. **Sincronización en vivo:** desde **Integración**, pulse **Abrir AppFlowy ↗**, cambie el *Estado procesal* de la causa nueva y luego pulse **Sincronizar ahora** en el portal: el cambio se refleja de inmediato sin base de datos intermedia.
4. **Expediente digital:** en la causa `AP11-V-2026-000842`, suba un escrito PDF y muéstrelo etiquetado en **Abrir OpenContracts ↗**.
5. **Borradores y tareas:** genere un borrador desde un modelo del repositorio y asigne una tarea al equipo; muéstrelos en AppFlowy (*Borradores por causa* y tablero Kanban).
6. **Hallazgos de IA y decisión indelegable:** importe respuestas de OpenContracts (o registre un hallazgo manual) y, como `juez`, apruébelo o rechácelo; la decisión se publica en *Discussions* de OpenContracts.
7. **Cierre y trazabilidad:** como `juez`, use **Publicar sentencia y cerrar** (pasa a *Cierre* y resguarda el criterio jurídico). Finalice mostrando la **Bitácora**, la vista **Integración** y **Configuración**.

---

## 8. Si algo falla

- **Los puntos de estado del portal están en rojo:** espere 2 minutos después de encender. Si sigue en rojo, ejecute `docker compose ps` y `docker compose restart <servicio>`.
- **Un escrito queda en «processing»:** la primera vez que se sube un PDF nuevo, Docling descarga sus modelos de OCR, lo que tarda unos minutos.
- **«JavaScript heap out of memory» al construir:** el instalador ya compila el frontend de OpenContracts con 6 GB para Node. Si aun así falla, suba la memoria de Docker Desktop (*Settings > Resources*, 10–12 GB) y vuelva a ejecutar `instalar.ps1`.
- **Docker Desktop se cierra al abrir** («Inference manager… dockerInference»): ciérrelo, ejecute `wsl --shutdown`, borre `%LOCALAPPDATA%\Docker\run`, ponga `"EnableDockerAI": false` en `%APPDATA%\Docker\settings-store.json` (UTF-8 sin BOM) y vuelva a abrirlo.
- **Puerto ocupado** (`8080`, `3000`, `8000` o `4000`): cierre el programa que lo usa o cambie `NGINX_PORT` en `appflowy/.env`.
- **Empezar de cero sin datos:** ejecute `docker compose down -v`, luego `docker compose up -d`, y después `python datos/cargar_demo.py` (requiere `pip install requests`).

---

## 9. Estructura de la carpeta

```text
docker-compose.yml      Archivo único que orquesta AppFlowy, OpenContracts y el Portal
.env                    Clave de Gemini y modelo de IA
appflowy/               AppFlowy Cloud (compose, nginx, PostgreSQL propio, SeaweedFS)
opencontracts/          OpenContracts 3.1.1 (compose, PostgreSQL propio y código en src/)
portal/                 Portal Único Lucern (FastAPI stateless, plantillas, CSS, logos SVG/PNG, SSO)
embedder/               Servicio de embeddings compatible con OpenContracts (384 dimensiones)
datos/                  PDF del expediente y normativa, y script de carga por el portal
respaldo/               Copia de los volúmenes con los datos de demostración
```
