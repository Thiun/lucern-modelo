# Enciende Lucern (despues de instalar). Tarda 1-2 minutos en responder.
Set-Location $PSScriptRoot
docker compose up -d
Start-Sleep 60
Start-Process "http://localhost:4000"
