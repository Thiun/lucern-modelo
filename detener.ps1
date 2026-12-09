# Apaga Lucern sin borrar datos y cierra Docker Desktop para liberar memoria.
Set-Location $PSScriptRoot
docker compose stop
docker desktop stop *> $null
Write-Host "Lucern apagado. Los datos se conservan."
