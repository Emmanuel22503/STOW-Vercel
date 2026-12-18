release: alembic upgrade head
web: uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8099} --proxy-headers --forwarded-allow-ips='*'
