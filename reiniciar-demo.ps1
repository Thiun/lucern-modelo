# Vuelve los datos al estado inicial de la demostracion (borra lo hecho en pruebas).
Set-Location $PSScriptRoot
docker compose down
foreach ($v in "minio_data","oc_media","oc_postgres_data","portal_db_data","postgres_data","redis_data") {
  docker run --rm -v "lucern_${v}:/v" -v "${PSScriptRoot}\respaldo:/b" alpine sh -c "rm -rf /v/* /v/..?* /v/.[!.]* 2>/dev/null; tar xzf /b/$v.tgz -C /v"
}
docker compose up -d
Write-Host "Datos de demostracion restaurados. Espere 1-2 minutos y abra http://localhost:4000"
