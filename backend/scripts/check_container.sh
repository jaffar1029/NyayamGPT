#!/usr/bin/env bash
# From backend/: bash scripts/check_container.sh. Only a disposable local DB is used.
set -euo pipefail
test -f .runtime/data/staging/active-count
name="nyayam-check-$(openssl rand -hex 6)"
tmp=$(mktemp -d)
cleanup() {
  docker rm -fv "$name-api" "$name-db" >/dev/null 2>&1 || true
  docker network rm "$name" >/dev/null 2>&1 || true
  rm -f "$tmp/key" "$tmp/cert"
  rmdir "$tmp"
}
trap cleanup EXIT
docker build --platform linux/amd64 -t nyayam-local:check .
docker image inspect nyayam-local:check --format 'Image bytes: {{.Size}}'
docker network create --internal "$name" >/dev/null
openssl req -x509 -newkey rsa:2048 -nodes -days 1 -subj /CN=pg \
  -addext 'subjectAltName=DNS:pg' -keyout "$tmp/key" -out "$tmp/cert" 2>/dev/null
chmod 644 "$tmp/cert"
export POSTGRES_PASSWORD="$(openssl rand -hex 24)"
export JWT_SECRET_KEY="$(openssl rand -hex 32)"
export DATABASE_URL="postgresql://postgres:$POSTGRES_PASSWORD@pg/postgres?sslmode=verify-full"
docker run -d --name "$name-db" --network "$name" --network-alias pg -e POSTGRES_PASSWORD \
  -v "$tmp:/tls:ro" postgres:17-bookworm bash -ec '
  install -m 600 -o postgres /tls/key /tmp/key
  install -m 644 -o postgres /tls/cert /tmp/server.crt
  exec docker-entrypoint.sh postgres -c ssl=on -c ssl_cert_file=/tmp/server.crt -c ssl_key_file=/tmp/key' >/dev/null
for i in {1..60}; do
  if docker exec "$name-db" pg_isready -h 127.0.0.1 -U postgres >/dev/null; then break; fi
  sleep 1
done
opts=(--network "$name" --platform linux/amd64 --cpus 1 --memory 2g
      -e DATABASE_URL -e JWT_SECRET_KEY -e GROQ_API_KEY=offline-placeholder
      -e 'CORS_ORIGINS=["https://portfolio.example.com"]'
      -e SSL_CERT_FILE=/tmp/test-ca.crt -v "$tmp/cert:/tmp/test-ca.crt:ro")
docker run --rm "${opts[@]}" nyayam-local:check sh -ec 'alembic upgrade head && alembic check'
docker run -d --name "$name-api" "${opts[@]}" nyayam-local:check >/dev/null
for i in {1..90}; do
  if docker exec "$name-api" python -c 'import urllib.request as u; u.urlopen("http://localhost:8080/health/ready",timeout=5)' 2>/dev/null; then
    docker stats --no-stream --format 'Memory: {{.MemUsage}}' "$name-api"
    docker exec "$name-api" sh -c 'echo "Peak cgroup bytes (includes probes):"; cat /sys/fs/cgroup/memory.peak || cat /sys/fs/cgroup/memory/memory.max_usage_in_bytes'
    exit 0
  fi
  sleep 2
done
echo "Local container did not become ready" >&2
exit 1
