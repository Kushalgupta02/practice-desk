#!/usr/bin/env bash
set -euo pipefail

# Start local Redis inside container if external REDIS_URL is not overridden
if [[ "${REDIS_URL:-redis://127.0.0.1:6379/0}" == *"127.0.0.1"* ]] || [[ "${REDIS_URL:-}" == *"localhost"* ]]; then
  redis-server --daemonize yes
fi

export DATABASE_URL="${DATABASE_URL:?Set DATABASE_URL (e.g. Neon/Supabase PostgreSQL)}"
export REDIS_URL="${REDIS_URL:-redis://127.0.0.1:6379/0}"
export JWT_SECRET_KEY="${JWT_SECRET_KEY:-$(python -c 'import secrets; print(secrets.token_hex(32))')}"
export LOCAL_STORAGE_PATH="${LOCAL_STORAGE_PATH:-/app/storage}"
export CORS_ORIGINS="${CORS_ORIGINS:-*}"

# Idempotent schema init + seed demo firms/fixtures on first boot
PYTHONPATH=/app python -m app.seed --import-fixtures

# Configure Nginx reverse proxy: /api/* -> FastAPI(:8000), /* -> Next.js(:3000)
cat <<'EOF' > /etc/nginx/sites-available/default
server {
    listen 7860;
    client_max_body_size 30M;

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
