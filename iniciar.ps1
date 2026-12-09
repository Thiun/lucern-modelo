# Enciende Lucern: abre Docker Desktop si hace falta, levanta los servicios y abre el portal.
Set-Location $PSScriptRoot

docker info *> $null
if ($LASTEXITCODE -ne 0) {
  Write-Host "Abriendo Docker Desktop..."
  $dd = Join-Path $env:ProgramFiles "Docker\Docker\Docker Desktop.exe"
  if (Test-Path $dd) { Start-Process $dd }
  for ($i = 0; $i -lt 60; $i++) {
    Start-Sleep 5
    docker info *> $null
    if ($LASTEXITCODE -eq 0) { break }
  }
  if ($LASTEXITCODE -ne 0) {
    Write-Host "Docker Desktop no arranco. Abralo a mano y vuelva a intentar."
    Read-Host "Pulse Enter para cerrar"
    exit 1
  }
}

Write-Host "Encendiendo Lucern..."
docker compose up -d
Write-Host "Esperando a que el portal responda (1-2 minutos)..."
$listo = $false
for ($i = 0; $i -lt 60; $i++) {
  try {
    $s = Invoke-RestMethod "http://localhost:4000/api/salud" -TimeoutSec 5
    if ($s.portal -and $s.appflowy -and $s.opencontracts -and $s.bd_puente) { $listo = $true; break }
  } catch {}
  Start-Sleep 5
}
if ($listo) { Write-Host "Lucern listo." } else { Write-Host "Algun servicio tarda mas de lo normal; se abre el portal igual." }
Start-Process "http://localhost:4000"
