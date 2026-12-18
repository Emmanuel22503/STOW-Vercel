# STOW by SALCOM (v2) — Multi-Location Stock & Dispatch

STOW is an installable multi-location stock control, blind-count receiving, and daily branch inventory web application built with **FastAPI**, **SQLAlchemy**, **Alembic**, and **PostgreSQL** (deployed unified on **Vercel** + **Neon PostgreSQL**).

## What's New in STOW v2

- **Daily Branch Stock-Out & Wastage Ledger (`/api/stock-out`, `/api/movements`)**: Branch managers, dispatchers, and owners can deduct daily sales, kitchen usage, or wastage/spoilage (with mandatory written reasons for wastage and strict branch RBAC scoping).
- **Owner Discrepancy Resolution Policy (`/api/variances/{id}/resolve`)**: When a blind count mismatches, the owner explicitly chooses:
  1. **Write-off Shrinkage Loss (`write_off_loss`)**: Credits the branch with the actual counted quantity, logs the missing quantity as a `write_off_loss` stock movement, and closes the transfer as `overridden`.
  2. **Require Blind Recount (`recount_requested`)**: Cleanly reverses any partial matched lines from pass 1, resets line counts, generates a fresh 6-character handoff code, and re-opens the transfer as `dispatched`.
- **Batch & Expiry Tracking**: Validate ISO expiry dates (`YYYY-MM-DD`), surface `Expired` and `Expiring within 30 days` warnings on Overview and Stock, and import/export batch & expiry columns via CSV.
- **Installable PWA + Offline Draft Queue**: Full web app manifest with PNG/maskable icons, in-app **Install STOW** prompt (+ iOS Safari guide), static-shell service worker, and browser-local drafts for Stock-In, Stock-Out, and Blind Physical Count. Drafts are manually synchronized from Offline Drafts when online; live inventory transactions remain server-authoritative.
- **Touch-First Mobile Receiving & QR Thermal Waybills**: Fixed mobile bottom navigation bar (`Receive`, `Stock`, `Stock-Out`, `Drafts`, `Menu`), numeric decimal keypads (`inputmode="decimal"`), short 6-character uppercase handoff codes, inline zero-dependency QR codes, and an **A4 / 80mm Thermal** print layout toggle.
- **Modular Backend & Exact Decimal Valuation**: Split into clean domain routers (`auth.py`, `inventory.py`, `transfers.py`), `Decimal` valuation math with PostgreSQL `NUMERIC(14,4)` quantities and `NUMERIC(14,2)` money, PostgreSQL-backed login rate limiting (`login_attempts`), additive Alembic migrations, and GitHub Actions PostgreSQL 16 CI (`.github/workflows/ci.yml`). Offline draft retries use stable idempotency keys to prevent duplicate stock movements.

## Quick Deploy (Vercel + Neon PostgreSQL)

1. Push the root contents of this repository to GitHub (e.g., `STOW-Vercel`).
2. Connect the repository to **Vercel** (auto-runs `sh scripts/build_vercel.sh` and serves `api/index.py`).
3. Ensure `DATABASE_URL` (Neon PostgreSQL) and `APP_SECRET_KEY` (32+ random characters) are set in Vercel Environment Variables.
4. On first deploy, STOW automatically runs additive Alembic migrations through `0004_decimal_storage_and_idempotency` without affecting any existing business records.

## Local Development & Verification

```bash
pip install -r requirements.txt
alembic upgrade head
pytest -v
```
