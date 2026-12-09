# ================================================================
#  LUCERN - instalacion del modelo funcional (Windows, PowerShell)
#  Uso:  clic derecho > "Ejecutar con PowerShell"  o
#        powershell -ExecutionPolicy Bypass -File .\instalar.ps1
#  Requisitos: Docker Desktop encendido y Git para Windows.
# ================================================================
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
Write-Host "== LUCERN: instalacion del modelo funcional ==" -ForegroundColor Cyan

docker info *> $null
if ($LASTEXITCODE -ne 0) { Write-Host "Docker Desktop no esta encendido. Abralo y vuelva a ejecutar." -ForegroundColor Red; exit 1 }
git --version *> $null
if ($LASTEXITCODE -ne 0) { Write-Host "Falta Git para Windows (https://git-scm.com/download/win)." -ForegroundColor Red; exit 1 }

# 1) Codigo oficial de OpenContracts v3.1.1 (sin convertir finales de linea: los scripts corren en Linux)
if (-not (Test-Path "opencontracts\src\compose")) {
  Write-Host "1/5 Descargando OpenContracts v3.1.1 desde GitHub..."
  git -c core.autocrlf=false clone --depth 1 --branch v3.1.1 https://github.com/Open-Source-Legal/OpenContracts.git opencontracts\src
} else { Write-Host "1/5 OpenContracts ya descargado." }

# 2) Construir imagenes propias (OpenContracts, portal, embeddings) y descargar las de AppFlowy
Write-Host "2/5 Construyendo y descargando imagenes (la primera vez tarda 20-40 min)..."
# Mas memoria para Node al compilar el frontend y una imagen a la vez (evita "heap out of memory")
$df = "opencontracts\src\frontend\Dockerfile"
if (-not (Select-String -Path $df -Pattern "max-old-space-size" -Quiet)) {
  (Get-Content $df) -replace '^RUN yarn build', 'RUN NODE_OPTIONS=--max-old-space-size=6144 yarn build' | Set-Content $df -Encoding ascii
}
$env:COMPOSE_PARALLEL_LIMIT = "1"
docker compose build oc_frontend
if ($LASTEXITCODE -ne 0) { Write-Host "Fallo la construccion del frontend de OpenContracts. Suba la memoria de Docker (Settings > Resources) y repita." -ForegroundColor Red; exit 1 }
docker compose build
if ($LASTEXITCODE -ne 0) { Write-Host "Fallo la construccion de imagenes. Revise el error arriba y vuelva a ejecutar (es reanudable)." -ForegroundColor Red; exit 1 }
docker compose pull --ignore-buildable
if ($LASTEXITCODE -ne 0) { Write-Host "Fallo la descarga de imagenes. Revise su conexion y vuelva a ejecutar." -ForegroundColor Red; exit 1 }

# 3) Crear contenedores y volumenes sin iniciarlos
Write-Host "3/5 Creando contenedores..."
docker compose create
if ($LASTEXITCODE -ne 0) { Write-Host "Fallo la creacion de contenedores." -ForegroundColor Red; exit 1 }

# 4) Restaurar los datos de demostracion (causa AP11-V-2026-000842 y demas) si es la primera vez
$marca = "respaldo\.restaurado"
if (-not (Test-Path $marca)) {
  Write-Host "4/5 Restaurando datos de demostracion..."
  foreach ($v in "minio_data","oc_media","oc_postgres_data","portal_db_data","postgres_data","redis_data") {
    docker run --rm -v "lucern_${v}:/v" -v "${PSScriptRoot}\respaldo:/b" alpine sh -c "rm -rf /v/* /v/..?* /v/.[!.]* 2>/dev/null; tar xzf /b/$v.tgz -C /v"
  }
  New-Item -ItemType File $marca | Out-Null
} else { Write-Host "4/5 Datos ya restaurados antes (no se tocan)." }

# 5) Iniciar todo
Write-Host "5/5 Iniciando Lucern..."
docker compose up -d
Write-Host "Esperando a que AppFlowy, OpenContracts y el portal respondan..."
for ($i = 0; $i -lt 60; $i++) {
  try { $s = Invoke-RestMethod http://localhost:4000/api/salud -TimeoutSec 5
        if ($s.portal -and $s.appflowy -and $s.opencontracts -and $s.bd_puente) { break } } catch {}
  Start-Sleep 10
}
& (Join-Path $PSScriptRoot "crear-accesos-directos.ps1")
Write-Host ""
Write-Host "Listo. Portal Unico: http://localhost:4000  (juez / lucern2026)" -ForegroundColor Green
Start-Process "http://localhost:4000"
