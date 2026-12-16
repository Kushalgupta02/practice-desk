#!/usr/bin/env bash
set -euo pipefail

# Start local PostgreSQL inside container unless external DATABASE_URL is explicitly provided
if [[ -z "${DATABASE_URL:-}" ]]; then
  PG_VER=$(ls /usr/lib/postgresql | sort -V | tail -n 1)
  PG_BIN="/usr/lib/postgresql/${PG_VER}/bin"
  PG_DATA="/app/pgdata"

  if [[ ! -d "${PG_DATA}/base" ]]; then
    mkdir -p "${PG_DATA}" /var/run/postgresql
    chown -R postgres:postgres "${PG_DATA}" /var/run/postgresql
    su - postgres -c "${PG_BIN}/initdb -D ${PG_DATA} --auth=trust"
  fi
  chown -R postgres:postgres "${PG_DATA}" /var/run/postgresql
  su - postgres -c "${PG_BIN}/pg_ctl -D ${PG_DATA} -l /tmp/postgres.log start"

  su - postgres -c "${PG_BIN}/psql -d postgres -tc \"SELECT 1 FROM pg_roles WHERE rolname='postgres'\" | grep -q 1 || ${PG_BIN}/createuser -s postgres"
  su - postgres -c "${PG_BIN}/psql -d postgres -c \"ALTER USER postgres WITH PASSWORD 'postgres';\""
  su - postgres -c "${PG_BIN}/psql -lqt | cut -d '|' -f 1 | grep -qw practicedesk || ${PG_BIN}/createdb -O postgres practicedesk"

  export DATABASE_URL="postgresql+psycopg2://postgres:postgres@127.0.0.1:5432/practicedesk"
fi

# Start local Redis inside container unless external REDIS_URL is overridden
if [[ -z "${REDIS_URL:-}" ]] || [[ "${REDIS_URL}" == *"127.0.0.1"* ]] || [[ "${REDIS_URL}" == *"localhost"* ]]; then
  redis-server --daemonize yes
  export REDIS_URL="redis://127.0.0.1:6379/0"
fi

export JWT_SECRET_KEY="${JWT_SECRET_KEY:-$(python -c 'import secrets; print(secrets.token_hex(32))')}"
export LOCAL_STORAGE_PATH="${LOCAL_STORAGE_PATH:-/app/storage}"
export CORS_ORIGINS="${CORS_ORIGINS:-*}"

# Create demo firms/users synchronously (<0.5s), then import fixtures via real pipeline in background
PYTHONPATH=/app python -m app.seed
PYTHONPATH=/app python -m app.seed --import-fixtures &

# Configure Nginx reverse proxy: /api/* -> FastAPI(:8000), /* -> Next.js(:3000)
cat <<'EOF' > /etc/nginx/sites-available/default
server {
    listen 7860;
    client_max_body_size 30M;
    proxy_read_timeout 120s;
    proxy_connect_timeout 30s;

    location /api/ {
        rewrite ^/api/(.*)$ /$1 break;
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }

    location / {
        proxy_pass http://127.0.0.1:3000;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }
}
EOF

nginx

PYTHONPATH=/app uvicorn app.main:app --host 127.0.0.1 --port 8000 &
PYTHONPATH=/app python -m app.worker &
PORT=3000 HOSTNAME=127.0.0.1 node /app/web/server.js
