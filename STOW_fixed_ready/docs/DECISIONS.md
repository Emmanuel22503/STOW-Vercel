# STOW architecture and implementation decisions (v2 — SALCOM Suite)

| Area | Confirmed decision | Implementation note |
|---|---|---|
| Business structure | Single business | One business with multiple locations; fast, clean operational isolation without multi-tenant overhead. |
| Offline functionality | Installable PWA + Offline Draft Queue | Static shell cached by `/sw.js`; Stock-In, Stock-Out, and blind Physical Count forms queue drafts in the current browser when offline. Users manually synchronize from Offline Drafts after reconnecting. Cross-branch dispatch and final verification remain server-authoritative; this is draft capture, not full offline transaction processing. |
| Inventory valuation | Weighted average (Exact Decimal) | Maintained per item and location using Python `Decimal`, PostgreSQL `NUMERIC(14, 4)` quantities, and `NUMERIC(14, 2)` monetary values. Origin cost is snapshotted on dispatch. |
| Daily stock consumption | Stock-Out & Wastage Ledger | Branches and warehouse staff record daily sales/usage (`stock_out`) and spoilage (`wastage`) via `stock_movements`. |
| Discrepancy resolution | Owner choice: Write-off Loss or Recount | Owner explicitly selects **Write-off Shrinkage Loss** (credits actual physical count at branch + logs shrinkage loss movement + marks transfer `overridden`) or **Require Recount** (reverses partial exact lines, resets counts, issues a fresh 6-char handoff code, and re-opens blind counting). |
| Production database | PostgreSQL (Neon) + Alembic | Production requires PostgreSQL with Alembic migrations (`0001` → `0004`) and DB-backed distributed login rate limiting. SQLite is for dev/testing only. |


## Offline draft persistence and retry safety

Drafts are browser-local and can be lost if the user clears site data or changes devices before synchronization. Storage errors are surfaced and must not be presented as successful saves. Every queued draft carries a stable idempotency key during synchronization. Stock-In and Stock-Out persist that key on the stock movement under a unique index; transfer receipts persist the key on the transfer. A repeated request with the same key is replayed rather than applied twice.
