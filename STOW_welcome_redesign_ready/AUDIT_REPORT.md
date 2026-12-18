# STOW — Full Project Audit Report

## Scope & Preserved Architecture Decisions
All confirmed business rules and architectural decisions were strictly preserved:
- **Business structure:** Single business with multiple locations (no multi-tenant isolation layer).
- **Offline functionality:** Installable PWA with browser-local offline draft capture for Stock-In, Stock-Out, and Blind Physical Count. Live `/api/*` transactions remain server-authoritative and require connectivity; drafts are manually synchronized when online.
- **Inventory valuation:** Per-item, per-location weighted-average cost with origin cost snapshotting on transfer dispatch.
- **Discrepancy resolution:** Owner-only Write-off Shrinkage Loss or Require Blind Recount. Both actions explicitly reconcile the relevant transfer quantities and write audit events.
- **Production database:** PostgreSQL with Alembic migrations (SQLite retained for local dev/testing only).

---

## Identified Issues & Resolution Matrix

### Critical
| # | Issue | Affected Files | Fix Applied |
|---|---|---|---|
| C1 | **Missing `itsdangerous` dependency crashes startup**: `SessionMiddleware` requires `itsdangerous`, omitted from `requirements.txt`. Clean install fails immediately with `ModuleNotFoundError`. | `requirements.txt` | Pinned `itsdangerous==2.2.0` (Python 3.11 & 3.12 compatible). |
| C2 | **Static-only root publish (`publish = "."`) exposed backend source code & SQLite database without an API host**: Deploying the repo root served `backend/`, `alembic/`, `tests/`, and `stow_dev.db` as static files, and left `/api/*` unconnected. | `vercel.json`, `api/index.py`, `scripts/build_vercel.sh`, `stow_dev.db` | Replaced Netlify with unified **Vercel** deployment: isolated static output to `public/` containing only public HTML/static assets + root `/sw.js`, removed `stow_dev.db`, and wired `/api/*` & `/health` to FastAPI via `api/index.py` on the same origin. |
| C3 | **FastAPI route shadowing broke CSV import (`422`)**: `POST /api/items/{item_id}` was registered before `POST /api/items/import`, causing every CSV import to fail integer path parsing with `422`. | `backend/main.py` | Moved `/api/items/export` and `/api/items/import` above `/api/items/{item_id}`. |
| C4 | **PostgreSQL `postgresql://` / `postgres://` URL driver crash & serverless pooling**: `requirements.txt` installs `psycopg[binary]` (v3), not `psycopg2`; standard host `DATABASE_URL` / `POSTGRES_URL` values crashed SQLAlchemy, and serverless functions require `NullPool` + unpooled migration URLs. | `backend/core/config.py`, `backend/core/database.py`, `alembic/env.py`, `backend/main.py` | Added `normalize_database_url()`, `POSTGRES_URL` & `DATABASE_URL_UNPOOLED` support, `NullPool` on Vercel, and advisory-locked Alembic auto-migration on cold start. |
| C5 | **Frontend/backend error & transfer payload incompatibilities**: `app.js` read `data.error` instead of FastAPI `data.detail`; `transfer_dict()` returned `lines` while UI iterated `t.items`, omitted `unit`, `sent_qty`, `counted_qty`, `variance_qty`, `total_value_ghs`, `dispatched_at`, `received_by_name`, and `total_loss_ghs`. | `backend/main.py`, `static/app.js`, `backend/models/entities.py` | Updated `app.js` to parse FastAPI `detail`, aligned `transfer_dict()` to return both `lines` and `items` with all UI fields, and added `Transfer.received_by` via Alembic migration `0002`. |
| C6 | **Blind-count security leak & inverted `blinded` flag**: `Transfer.blinded` was static `True` for all users (blocking owner/dispatcher print & handoff views) while API JSON still returned `qty_sent` to destination branch managers before physical count. | `backend/main.py` | Computed `blinded` dynamically per viewer (`branch_manager` at destination while `dispatched`). Redacted `qty`/`qty_sent`/`sent_qty`/`total_value_ghs`/`dispatched_unit_cost` when blinded; hid branch manager incoming `in_transit_value_ghs` on overview & locations. |

### High
| # | Issue | Affected Files | Fix Applied |
|---|---|---|---|
| H1 | **Missing authenticated HTML pages & broken landing CTAs**: `index.html` links scrolled to `#workspace`/`#audience`; `/setup`, `/login`, `/app`, `/receive`, `/waybill/{id}/print` routes did not exist even though `app.js` and `style.css` already implemented them. | `index.html`, `setup.html`, `login.html`, `app.html`, `waybill.html`, `backend/main.py`, `static/app.js` | Wired `index.html` CTAs to `/login` and `/setup`; added pure static HTML shells hydrated via `/api/me` and `/api/setup/status` so they work identically on both Vercel and local FastAPI. |
| H2 | **Stale session CSRF lockout on `/api/login` & reverse-proxy origin mismatch**: Signed-in users visiting `/login` were blocked with `403` because `verify_csrf` skipped CSRF only when `not expected`. | `backend/api/deps.py` | Validated trusted `Origin`/`Referer` (including `X-Forwarded-Proto`/`Host`) on `/api/login` and `/api/setup` even when replacing an existing session. |
| H3 | **Concurrency & deadlock risks on transfer receipt and variance resolution**: `receive_transfer` locked `TransferLine` rows in arbitrary order and validated counts mid-loop; `resolve_variance` lacked `FOR UPDATE` row locking; `record_event` did not flush between sequential events in one transaction. | `backend/main.py`, `backend/core/audit.py` | Ordered `TransferLine` by `item_id ASC`, validated all counts before mutating DB, added `with_for_update()` on `resolve_variance` and `set_user_status`, and flushed inside `record_event()`. |
| H4 | **Hardcoded zeros & missing fields on `/api/items`, `/api/locations`, `/api/variances`, `/api/users`**: `in_transit_value_ghs` and `total_loss_ghs` were hardcoded `0`; `/api/items` omitted `low_stock`, `total_in_transit`, `total_value_ghs`; `/api/users` omitted `location_name`. | `backend/main.py` | Computed accurate weighted-average values, in-transit totals, variance loss totals, `low_stock` flags, and user `location_name`, removing N+1 redundant queries. |
| H5 | **Input validation gaps & unhandled 500s**: Float IDs silently truncated, `int("abc")` crashed `add_user`, duplicate CSV SKUs caused unhandled `IntegrityError`, `"false"` parsed truthy in `bool("false")`, inactive items/locations accepted stock/transfers, duplicate emails allowed, and no login rate limiting. | `backend/main.py`, `backend/models/entities.py` | Added `positive_int`, `clean_str`, `parse_bool`, `csv_safe`, active checks on items/locations, duplicate email guard, BOM/duplicate-SKU CSV handling, sliding-window login rate limiter (`429`), and timing-safe `hmac.compare_digest` for handoff codes. |
| H6 | **Missing production security headers, health DB check, dynamic `PORT`, and hosting manifests**: FastAPI emitted no CSP/frame/nosniff headers, exposed `/docs` in production, `/health` did not check DB connectivity, and `run.py` hardcoded port `8099`. | `backend/main.py`, `run.py`, `vercel.json`, `Procfile`, `Dockerfile` | Added security headers middleware + Vercel edge headers, disabled `/docs` in production, verified `SELECT 1` in `/health`, added `PORT`/`HOST` + proxy headers in `run.py`, and created `vercel.json`, `Procfile`, and `Dockerfile`. |

### Medium
| # | Issue | Affected Files | Fix Applied |
|---|---|---|---|
| M1 | **Incomplete PWA installability**: Manifest existed without a registered service worker. | `static/sw.js`, `static/app.js`, `backend/main.py`, `vercel.json` | Added `/sw.js` caching static assets only and returning HTTP 503 JSON offline error for `/api/*`. |
| M2 | **UI/API form mismatches**: Stock-in modal lacked purchase `unit_cost_ghs` input; Add User modal specified `minlength="4"` while backend enforced 8 chars; `renderTeamView` used `window.alert`. | `static/app.js`, `app.html` | Added purchase unit cost input to Stock-In modal, aligned password minimum to 8 chars, and replaced `window.alert` with inline `#team-error`. |
| M3 | **Database integrity & Alembic migration readiness**: `TransferLine` lacked DB-level unique `(transfer_id, item_id)` constraint; SQLite dev/test did not enforce `PRAGMA foreign_keys=ON`; `0002` migration needed SQLite batch compatibility. | `backend/core/database.py`, `backend/models/entities.py`, `alembic/versions/0002_integrity_and_receipt.py` | Enabled SQLite FK enforcement, added `uq_transfer_line_item` and `transfers.received_by`, and verified `alembic upgrade/downgrade/upgrade`. |

### Low (No Business-Rule Changes Performed)
| # | Observation | Status |
|---|---|---|
| L1 | Offline draft capture is device/browser-local and requires the user to open Offline Drafts to synchronize. It is not full offline transactional operation. | Landing copy and architecture documentation clarified; storage failures are surfaced to the user. |
| L2 | Offline retries could previously double-apply Stock-In or Stock-Out if the server committed but the response was lost. | Stable draft IDs are sent as idempotency keys and persisted with a unique stock-movement index; transfer receipts persist the key on the transfer. |
| L3 | PostgreSQL monetary fields were migrated to NUMERIC but ORM models still declared Float, and several quantity fields remained Float. | ORM models and additive migration `0004_decimal_storage_and_idempotency` now align quantities and monetary fields with NUMERIC precision. |
| L4 | Item search query was sent by the frontend but ignored by the backend; onboarding expected a differently named transfer flag. | Backend filters item name/SKU/category and frontend uses the API `has_transfers` field. |


## Welcome Page and Mobile Experience Refresh
The approved public-page refresh is implemented in the corrected source package:
- The welcome header now contains only the STOW mark/name and an icon-only sun/moon theme toggle. The hero no longer repeats the STOW logo/name or repeats account actions in the header.
- The landing page is responsive across desktop and phone widths and retains the existing audience photographs, with short descriptions written for shop owners, pharmacy teams, mini-mart operators, restaurant/kitchen managers, and wholesale distributors.
- The long explanatory sections beneath the workspace preview have been removed. The closing message remains “Empty workspace. Ready in two minutes.” and “STOW by SALCOM” is placed in the footer.
- `/install` is a dedicated mobile web-app guide. It explains browser-based home-screen installation and provides a native install prompt only when the browser exposes one; no app-store listing or separate native application is implied.
- The theme preference remains shared across welcome, sign-in, setup, legal pages, and the workspace. The public closing CTA now follows the selected theme instead of remaining dark in light mode.
- A first-run workspace walkthrough explains Overview (where available), Stock, Transfers, Movements, and Offline Drafts. It has Back, Next, Finish, and Skip controls and stores its completion state per signed-in user in the current browser.

Validation after this refresh: JavaScript syntax checks, Python compilation, JSON validation, and the 30-test local suite pass. A local Chromium visual pass could not be completed because browser navigation to the local preview was blocked by the execution environment; the page should still be visually checked on a phone and desktop after Vercel preview deployment.
