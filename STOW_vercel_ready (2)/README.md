# STOW by SALCOM (v2) — Multi-Location Stock & Dispatch

STOW is an installable multi-location stock control, blind-count receiving, and daily branch inventory web application built with **FastAPI**, **SQLAlchemy**, **Alembic**, and **PostgreSQL** (deployed unified on **Vercel** + **Neon PostgreSQL**).

## What's New in STOW v2

- **Daily Branch Stock-Out & Wastage Ledger (`/api/stock-out`, `/api/movements`)**: Branch managers, dispatchers, and owners can deduct daily sales, kitchen usage, or wastage/spoilage (with mandatory written reasons for wastage and strict branch RBAC scoping).
- **Owner Discrepancy Resolution Policy (`/api/variances/{id}/resolve`)**: When a blind count mismatches, the owner explicitly chooses:
  1. **Write-off Shrinkage Loss (`write_off_loss`)**: Credits the branch with the actual counted quantity, logs the missing quantity as a `write_off_loss` stock movement, and closes the transfer as `overridden`.
  2. **Require Blind Recount (`recount_requested`)**: Cleanly reverses any partial matched lines from pass 1, resets line counts, generates a fresh 6-character handoff code, and re-opens the transfer as `dispatched`.
- **Batch & Expiry Tracking**: Validate ISO expiry dates (`YYYY-MM-DD`), surface `Expired` and `Expiring within 30 days` warnings on Overview and Stock, and import/export batch & expiry columns via CSV.
- **Installable PWA + Offline Draft Queue**: Full web app manifest with PNG/maskable icons, in-app **Install STOW** prompt (+ iOS Safari guide), `stow-shell-v2` service worker, and local **Offline Draft Queue** for Stock-In, Stock-Out, and Blind Physical Count entries synced securely when internet returns.
- **Touch-First Mobile Receiving & QR Thermal Waybills**: Fixed mobile bottom navigation bar (`Receive`, `Stock`, `Stock-Out`, `Drafts`, `Menu`), numeric decimal keypads (`inputmode="decimal"`), short 6-character uppercase handoff codes, inline zero-dependency QR codes, and an **A4 / 80mm Thermal** print layout toggle.
- **Modular Backend & Exact Decimal Valuation**: Split into clean domain routers (`auth.py`, `inventory.py`, `transfers.py`), exact `Decimal` valuation math (`backend/services/inventory.py`), PostgreSQL-backed distributed login rate limiting (`login_attempts`), additive Alembic migration `0003`, and GitHub Actions PostgreSQL 16 CI (`.github/workflows/ci.yml`).

## Quick Deploy (Vercel + Neon PostgreSQL)

1. Push the root contents of this repository to GitHub (e.g., `STOW-Vercel`).
2. Connect the repository to **Vercel** (auto-runs `sh scripts/build_vercel.sh` and serves `api/index.py`).
3. Ensure `DATABASE_URL` (Neon PostgreSQL) and `APP_SECRET_KEY` (32+ random characters) are set in Vercel Environment Variables.
4. On first deploy, STOW automatically runs additive Alembic migration `0003_v2_stockout_reconciliation` without affecting any existing business records.

## Local Development & Verification

```bash
pip install -r requirements.txt
alembic upgrade head
pytest -v
```
