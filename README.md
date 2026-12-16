# STOW — Multi-Location Stock & Dispatch

Audited and deployment-ready combined frontend and FastAPI/PostgreSQL backend for STOW, configured for unified **Vercel + PostgreSQL (Neon/Supabase)** deployment.

## Project layout

- `index.html`, `setup.html`, `login.html`, `app.html`, `waybill.html`, `privacy.html`, `terms.html`: public and workspace frontend pages (static HTML hydrated via `/api/*`)
- `static/`: frontend stylesheet, JavaScript, PWA manifest, service worker (`sw.js`), and images
- `api/index.py`: Vercel Python ASGI entrypoint exporting FastAPI `app`
- `scripts/build_vercel.sh` & `vercel.json`: isolated Vercel frontend build (`public/`) with same-origin `/api/*` & `/health` rewrites and security headers
- `backend/`: FastAPI application, API dependencies, models, and core services
- `alembic/`: PostgreSQL/SQLite database migrations (`0001_backend_foundation`, `0002_integrity_and_receipt`)
- `Procfile`, `Dockerfile`: optional container/PaaS backend deployment manifests
- `tests/`: automated integrity, security, migration, and Vercel packaging tests
- `AUDIT_REPORT.md` & `DEPLOYMENT.md`: full audit report and step-by-step production deployment instructions

## Local development

1. Use Python 3.11 or 3.12 (`.python-version` pins `3.12`).
2. Create and activate a virtual environment:
   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```
3. Copy `.env.example` to `.env` and configure settings (or omit `.env` to use local SQLite development defaults).
4. Apply migrations and start the app:
   ```bash
   alembic upgrade head
   python run.py
   ```
5. Open `http://localhost:8099/` (landing), `http://localhost:8099/setup` (first-run setup), `http://localhost:8099/login`, or `http://localhost:8099/app`.
6. Run tests: `pytest -v`

## Production deployment

See [`DEPLOYMENT.md`](DEPLOYMENT.md) for **Vercel + Neon/Supabase PostgreSQL** deployment steps and [`AUDIT_REPORT.md`](AUDIT_REPORT.md) for the complete technical audit and known limitations.
