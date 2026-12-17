# STOW v2 Deployment Guide (Vercel + Neon PostgreSQL)

## Upgrading an Existing Live Deployment (e.g., `stow-vercel.vercel.app`)

STOW v2 is 100% backward-compatible with existing STOW v1 Neon PostgreSQL databases via additive Alembic migration `0003_v2_stockout_reconciliation`.

1. **Extract `STOW_vercel_ready.zip`** directly into your local `STOW-Vercel` Git repository folder (replacing files at the repository root — do not nest inside a subfolder).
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
   - On the first request, `AUTO_MIGRATE=true` applies `0003_v2_stockout_reconciliation` safely (adding `stock_movements`, `login_attempts`, `variances.resolution_action`, and upgrading PostgreSQL monetary columns to `NUMERIC(14, 2)`).
   - Visit `/health` to confirm `{"status": "ok", "database": "ok"}`, then sign in at `/login`.

## Continuous Integration (PostgreSQL 16)

GitHub Actions automatically runs `.github/workflows/ci.yml` on every push and pull request to verify Alembic upgrade/downgrade cycles and the full 21-test `pytest` suite against a real `postgres:16-alpine` container.
