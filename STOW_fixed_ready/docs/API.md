# API contract

All protected endpoints require the `stow_session` session cookie. Mutating requests require `X-CSRF-Token`, obtained from `/api/me` after login. First-run setup is permitted only while no user exists.

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Health check |
| GET | `/api/setup/status` | First-run status |
| POST | `/api/setup` | Create owner and primary location |
| POST | `/api/login` | Authenticate |
| POST | `/api/logout` | End session |
| GET | `/api/me` | Current user and CSRF token |
| GET/POST | `/api/locations` | List/create locations |
| GET/POST | `/api/items` | List/create items; GET supports `q` search across name, SKU, and category |
| POST | `/api/items/{id}` | Update item metadata |
| GET | `/api/items/export` | CSV export |
| POST | `/api/items/import` | CSV import |
| POST | `/api/stock-in` | Receive purchased stock |
| POST | `/api/stock-out` | Record daily sales/usage or wastage |
| GET | `/api/movements` | List stock movement ledger entries |
| GET | `/api/overview` | Dashboard totals |
| GET/POST | `/api/transfers` | List/create waybills |
| GET | `/api/transfers/{id}` | Waybill detail |
| POST | `/api/transfers/{id}/receive` | Submit destination count |
| GET | `/api/variances` | List discrepancies |
| POST | `/api/variances/{id}/resolve` | Owner authorization |
| GET/POST | `/api/users` | List/create users |
| POST | `/api/users/{id}/status` | Activate/deactivate user |
| GET | `/api/audit` | Audit events |
| GET | `/api/audit/verify` | Verify audit hash chain |

The API schema is still a first implementation baseline. Validate all response properties against the full authenticated application before production integration.

## Important request details

- `POST /api/stock-in` accepts `item_id`, `location_id`, `quantity`, optional `unit_cost_ghs`, and optional `note`. `unit_cost_ghs` is the incoming purchase unit cost; if omitted, the item's current master cost is used as a compatibility fallback.
- `POST /api/transfers` accepts `origin_id`, `dest_id`, optional `driver_name` and `vehicle_plate`, and `lines: [{item_id, qty}]`. An item may appear only once per transfer.
- `GET /api/transfers/{id}` returns the handoff code to owners and dispatchers, and to the destination branch manager while the transfer is awaiting receipt. It is not returned to the origin branch manager or unrelated branches.
- `POST /api/transfers/{id}/receive` requires `handoff_code` and a `counts` object keyed by item ID. A second independent receipt attempt is rejected; a retry carrying the same `Idempotency-Key` replays the successful result.
- Branch managers see only their assigned location's transfers and related variances. An unassigned branch-manager account is denied access to branch-scoped data.
- Quantities and costs must be finite numbers; quantities cannot be negative, and stock-in/transfer quantities must be greater than zero. Quantities persist as `NUMERIC(14, 4)` and monetary fields as `NUMERIC(14, 2)` in PostgreSQL.
- Offline draft sync requests send a stable `Idempotency-Key`. Stock-In and Stock-Out store it on the stock movement; transfer receipt stores it on the transfer. Repeating a request with the same key does not apply the movement twice.

## Weighted-average cost behavior

Stock balances are valued per item and location. Each transfer line stores the origin balance's weighted-average unit cost at dispatch. That snapshot is used for in-transit valuation and for costing exact-count quantities when received, so later receipts at the origin cannot rewrite the cost of goods already dispatched.
