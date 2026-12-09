#!/usr/bin/env bash
# LUCERN - instalacion del modelo funcional (Linux / macOS). Requisitos: Docker y git.
set -euo pipefail
cd "$(dirname "$0")"
echo "== LUCERN: instalacion del modelo funcional =="
docker info >/dev/null || { echo "Docker no esta encendido."; exit 1; }
if [ ! -d opencontracts/src/compose ]; then
  echo "1/5 Descargando OpenContracts v3.1.1..."
  git -c core.autocrlf=false clone --depth 1 --branch v3.1.1 https://github.com/Open-Source-Legal/OpenContracts.git opencontracts/src
fi
echo "2/5 Construyendo y descargando imagenes..."
grep -q max-old-space-size opencontracts/src/frontend/Dockerfile || sed -i.bak 's/^RUN yarn build/RUN NODE_OPTIONS=--max-old-space-size=6144 yarn build/' opencontracts/src/frontend/Dockerfile
export COMPOSE_PARALLEL_LIMIT=1
docker compose build oc_frontend
docker compose build
docker compose pull --ignore-buildable
echo "3/5 Creando contenedores..."
docker compose create
if [ ! -f respaldo/.restaurado ]; then
  echo "4/5 Restaurando datos de demostracion..."
  for v in minio_data oc_media oc_postgres_data portal_db_data postgres_data redis_data; do
    docker run --rm -v "lucern_${v}:/v" -v "$PWD/respaldo:/b" alpine sh -c "rm -rf /v/* /v/..?* /v/.[!.]* 2>/dev/null; tar xzf /b/$v.tgz -C /v"
  done
  touch respaldo/.restaurado
fi
echo "5/5 Iniciando Lucern..."
docker compose up -d
for i in $(seq 60); do
  curl -fs http://localhost:4000/api/salud | grep -q '"opencontracts":true' && break || sleep 10
done
echo "Listo. Portal Unico: http://localhost:4000  (juez / lucern2026)"
