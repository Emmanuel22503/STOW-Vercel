# STOW — Production Deployment Guide (Vercel + PostgreSQL)

STOW deploys as a **single unified project on Vercel**:
- **Static Frontend & PWA** (`public/`): built by `scripts/build_vercel.sh`, exposing **only** the public HTML pages, `static/` assets, and root `/sw.js` (never exposing `backend/`, `alembic/`, `api/`, or local databases).
- **FastAPI Backend** (`api/index.py`): runs as a Vercel Python Serverless Function on the **same origin** as the frontend (`/api/*` and `/health`), so `HttpOnly; Secure; SameSite=Lax` session cookies and CSRF protection work out of the box without cross-origin configuration.
- **PostgreSQL Database** (Neon or Supabase): connected via Vercel Storage or `DATABASE_URL`.

---

## Step 1: Extract and Push to GitHub

1. **Unzip** `STOW_vercel_ready.zip` on your computer.
2. Confirm that `vercel.json`, `api/index.py`, `requirements.txt`, `index.html`, `backend/`, and `static/` are directly at the **root** of your repository (do **not** upload the `.zip` file itself or nest files inside an extra subfolder).
3. Push the extracted files to your GitHub repository.

---

## Step 2: Import into Vercel & Attach PostgreSQL

1. Go to [vercel.com](https://vercel.com) → **Add New → Project** and import your GitHub repository.
2. Vercel automatically detects `vercel.json`:
   - **Build Command:** `sh scripts/build_vercel.sh`
   - **Output Directory:** `public`
   - **API Entrypoint:** `api/index.py` (Python 3.12 via `.python-version` / `runtime.txt`)
3. Connect a PostgreSQL database before deploying:
   - In your Vercel project, go to **Storage → Create Database → Neon** (or **Supabase** from the Marketplace) and link it to the project.
   - Vercel automatically injects `DATABASE_URL` / `POSTGRES_URL` (and unpooled `DATABASE_URL_UNPOOLED` / `POSTGRES_URL_NON_POOLING` for Alembic migrations).
   - If you use an external PostgreSQL host instead, manually add `DATABASE_URL` in **Settings → Environment Variables**.
4. Add one required secret environment variable in **Settings → Environment Variables**:
   - **`APP_SECRET_KEY`**: a random string of at least 32 characters (for example generated with `python -c "import secrets; print(secrets.token_urlsafe(48))"`).
5. Click **Deploy**.

### What STOW Configures Automatically on Vercel
When running on Vercel (`VERCEL=1`), STOW automatically handles:
- `APP_ENV=production` on production deployments (`VERCEL_ENV=production`)
- `SESSION_COOKIE_SECURE=true`
- `CORS_ORIGINS` derived from your Vercel HTTPS domain (`VERCEL_PROJECT_PRODUCTION_URL` and `VERCEL_URL`) — if you attach a custom domain, add `CORS_ORIGINS=https://your-custom-domain.com` in Vercel Environment Variables
- `NullPool` on SQLAlchemy connections to work cleanly with Neon/Supabase PgBouncer pooling
- Automatic `alembic upgrade head` once per cold start under a PostgreSQL advisory lock (using `DATABASE_URL_UNPOOLED` / `POSTGRES_URL_NON_POOLING` when present)
- Automatic normalization of `postgres://` and `postgresql://` URLs to `postgresql+psycopg://`

---

## Step 3: Post-Deployment Verification Checklist

1. Open `https://your-project.vercel.app/health` and confirm:
   ```json
   {"status":"ok","service":"stow-api","database":"ok"}
   ```
2. Open `https://your-project.vercel.app/setup` and complete first-run business & owner account creation.
3. Confirm `/setup` redirects to `/login` once configured, and `/backend/main.py` returns `404`.
4. Sign in at `/login`, add a branch location, receive stock with a purchase unit cost, dispatch a waybill, and test blind-count receiving with a `branch_manager` account.
5. Verify the Activity tab confirms `"valid": true` for the tamper-evident audit hash chain.

---

## Optional Self-Hosted / Container Deployment (Docker, Railway, Fly.io)
If you prefer a traditional always-on Python server instead of Vercel:
- **Docker / Cloud Run / Fly.io:** Build and run the included `Dockerfile`.
- **Railway / Heroku:** Uses the included `Procfile` and `.python-version` (`3.12`).
- Required production environment variables:
  - `APP_ENV=production`
  - `APP_SECRET_KEY=<random 32+ character string>`
  - `DATABASE_URL=<PostgreSQL connection string>`
  - `SESSION_COOKIE_SECURE=true`
  - `SESSION_COOKIE_SAMESITE=lax`
  - `SESSION_TTL_HOURS=12`
  - `CORS_ORIGINS=https://your-domain.com`
