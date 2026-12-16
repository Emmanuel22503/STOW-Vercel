# STOW architecture and implementation decisions

| Area | Confirmed decision | Implementation note |
|---|---|---|
| Business structure | Single business | One business with multiple locations; no multi-tenant isolation layer. |
| Offline functionality | PWA | Installable PWA direction. Transactional offline synchronization is not implemented. |
| Inventory valuation | Weighted average | Weighted average is maintained per item and location. |
| Discrepancy resolution | Owner | Only the owner can authorize a variance resolution. The stock reconciliation policy remains undecided. |
| Production database | PostgreSQL | Production startup requires PostgreSQL and migrations. SQLite is for development/testing only. |

## Cost handling

Stock-in accepts `unit_cost_ghs` as the incoming purchase unit cost. If omitted, the current item master unit cost is used as a compatibility fallback. Dispatch snapshots the origin location's weighted-average unit cost on the transfer line; in-transit valuation and exact-count receipt use this snapshot.

## Transfer discrepancy boundary

Short and excess receipt quantities create an open variance. The backend does not infer how the physical discrepancy should affect stock. Owner authorization records the reason and changes the transfer state to `overridden`; it does not itself reconcile the inventory balance.
