# STOW architecture and implementation decisions (v2 — SALCOM Suite)

| Area | Confirmed decision | Implementation note |
|---|---|---|
| Business structure | Single business | One business with multiple locations; fast, clean operational isolation without multi-tenant overhead. |
| Offline functionality | Installable PWA + Offline Draft Queue | Static shell cached by `/sw.js`; Stock-In and blind Physical Count forms queue drafts locally when offline and sync once connectivity returns. Cross-branch dispatch & final verification remain server-authoritative. |
| Inventory valuation | Weighted average (Exact Decimal) | Maintained per item and location using Python `Decimal` and PostgreSQL `NUMERIC(14, 2)`. Origin cost is snapshotted on dispatch. |
| Daily stock consumption | Stock-Out & Wastage Ledger | Branches and warehouse staff record daily sales/usage (`stock_out`) and spoilage (`wastage`) via `stock_movements`. |
| Discrepancy resolution | Owner choice: Write-off Loss or Recount | Owner explicitly selects **Write-off Shrinkage Loss** (credits actual physical count at branch + logs shrinkage loss movement + marks transfer `overridden`) or **Require Recount** (reverses partial exact lines, resets counts, issues a fresh 6-char handoff code, and re-opens blind counting). |
| Production database | PostgreSQL (Neon) + Alembic | Production requires PostgreSQL with Alembic migrations (`0001` → `0003`) and DB-backed distributed login rate limiting. SQLite is for dev/testing only. |
