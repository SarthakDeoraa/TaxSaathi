#!/bin/sh
set -e

mkdir -p /app/data/exports
python scripts/index_knowledge_base.py --if-needed

exec uvicorn taxsaathi.main:create_app \
    --factory \
    --host 0.0.0.0 \
    --port "${PORT:-8000}" \
    --proxy-headers \
    --forwarded-allow-ips="*"
