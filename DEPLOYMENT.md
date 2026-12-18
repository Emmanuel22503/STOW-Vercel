# STOW v2 Deployment Guide (Vercel + Neon PostgreSQL)

## Upgrading an Existing Live Deployment (e.g., `stow-vercel.vercel.app`)

The corrected STOW package keeps the existing business architecture and applies additive Alembic migrations through `0004_decimal_storage_and_idempotency`. It also refreshes the responsive welcome page, publishes a dedicated `/install` guide for the mobile web app, and adds a skippable first-run workspace walkthrough.

1. **Extract the corrected STOW package** directly into your local `STOW-Vercel` Git repository folder (replacing files at the repository root — do not nest inside a subfolder).
2. **Verify your existing Vercel Environment Variables** (no changes needed if already live):
   - `DATABASE_URL` (or Neon `POSTGRES_URL` + `DATABASE_URL_UNPOOLED`)
   - `APP_SECRET_KEY` (32+ character secret)
3. **Push to GitHub (`main` branch)**:
   ```bash
   git add -A
   git commit -m "Upgrade STOW to v2 (Stock-Out, Expiry, Offline Drafts, QR Waybills)"
   git push origin main
   ```
4. **Automatic Migration & Live Verification**:
   - Vercel automatically runs `sh scripts/build_vercel.sh` and deploys `api/index.py`.
   - On the first request, `AUTO_MIGRATE=true` applies pending migrations through `0004_decimal_storage_and_idempotency`, including decimal inventory storage and idempotency fields.
   - Visit `/health` to confirm `{"status": "ok", "database": "ok"}`, then visit `/welcome`, `/install`, and `/login` to verify the public experience and sign-in route.

## Continuous Integration (PostgreSQL 16)

GitHub Actions automatically runs `.github/workflows/ci.yml` on every push and pull request to verify Alembic upgrade/downgrade cycles and the automated `pytest` suite against a real `postgres:16-alpine` container. The local final package check currently passes 30 tests; the remote PostgreSQL CI run must still be confirmed after the package is pushed.
