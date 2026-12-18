from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal
import csv
import io
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.api.deps import current_user, require_roles, verify_csrf
from backend.core.audit import record_event
from backend.core.database import get_db
from backend.models.entities import AppSetting, Item, Location, StockBalance, StockMovement, Transfer, TransferLine, User, Variance
from backend.services.inventory import (
    clean_str,
    compute_line_value,
    compute_weighted_average_cost,
    csv_safe,
    expiry_status_for_date,
    finite_number,
    money_float,
    positive_int,
    qty_float,
    quantize_money,
    quantize_qty,
    validate_iso_date,
)

router = APIRouter(tags=["inventory"])


def _main_location_id(db: Session) -> int | None:
    setting = db.get(AppSetting, "main_location_id")
    if setting and setting.value.isdigit():
        return int(setting.value)
    first = db.scalar(select(Location).order_by(Location.id))
    return first.id if first else None


def branch_location_filter(stmt, user: User):
    if user.role == "branch_manager":
        if user.location_id is None:
            raise HTTPException(403, "Your account is not assigned to a branch.")
        return stmt.where((Transfer.origin_id == user.location_id) | (Transfer.dest_id == user.location_id))
    return stmt


@router.get("/api/overview")
def overview(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role == "branch_manager" and user.location_id is None:
        raise HTTPException(403, "Your account is not assigned to a branch.")
    loc_ids = (
        [user.location_id]
        if user.role == "branch_manager"
        else [x.id for x in db.scalars(select(Location).where(Location.active.is_(True)))]
    )
    balances = db.scalars(select(StockBalance).where(StockBalance.location_id.in_(loc_ids))).all() if loc_ids else []
    available_dec = sum((compute_line_value(x.quantity, x.average_cost) for x in balances), Decimal("0.00"))

    transfer_stmt = select(Transfer).where(Transfer.status == "dispatched")
    transfer_stmt = branch_location_filter(transfer_stmt, user)
    active_transfers = db.scalars(transfer_stmt).all()
    pending = len(active_transfers)

    if user.role == "branch_manager":
        transit_value = None
    else:
        transit_dec = Decimal("0.00")
        if active_transfers:
            tr_ids = [tr.id for tr in active_transfers]
            for ln in db.scalars(select(TransferLine).where(TransferLine.transfer_id.in_(tr_ids))):
                transit_dec += compute_line_value(ln.qty_sent, ln.dispatched_unit_cost or 0)
        transit_value = money_float(transit_dec)

    variance_stmt = select(Variance).where(Variance.status == "open")
    if user.role == "branch_manager":
        variance_stmt = variance_stmt.join(Transfer, Variance.transfer_id == Transfer.id).where(
            (Transfer.origin_id == user.location_id) | (Transfer.dest_id == user.location_id)
        )
    open_variances = db.scalar(select(func.count()).select_from(variance_stmt.subquery())) or 0

    # Expiry alerts & today's stock-out summary
    active_items = db.scalars(select(Item).where(Item.active.is_(True))).all()
    expiring_soon = 0
    expired_count = 0
    for it in active_items:
        st, _ = expiry_status_for_date(it.expiry_date)
        if st == "expired":
            expired_count += 1
        elif st == "expiring_soon":
            expiring_soon += 1

    today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=None)
    mv_q = select(StockMovement).where(
        StockMovement.movement_type.in_(["stock_out", "wastage"]),
        StockMovement.created_at >= today_start,
    )
    if loc_ids:
        mv_q = mv_q.where(StockMovement.location_id.in_(loc_ids))
    today_mvs = db.scalars(mv_q).all()
    today_stock_out_dec = sum((quantize_money(m.total_value_ghs) for m in today_mvs), Decimal("0.00"))

    total_locations = db.scalar(select(func.count()).select_from(Location).where(Location.active.is_(True))) or 0
    total_items = len(active_items)
    total_transfers = db.scalar(select(func.count()).select_from(Transfer)) or 0

    return {
        "available_value_ghs": money_float(available_dec),
        "in_transit_value_ghs": transit_value,
        "pending_transfers": pending,
        "open_variances": open_variances,
        "expiring_soon_count": expiring_soon,
        "expired_count": expired_count,
        "today_stock_out_value_ghs": money_float(today_stock_out_dec),
        "onboarding": {
            "has_branch": total_locations > 1,
            "has_items": total_items > 0,
            "has_transfers": total_transfers > 0,
        },
    }


@router.get("/api/locations")
def list_locations(user: User = Depends(current_user), db: Session = Depends(get_db)):
    q = select(Location).where(Location.active.is_(True)).order_by(Location.id)
    if user.role == "branch_manager":
        if user.location_id is None:
            raise HTTPException(403, "Your account is not assigned to a branch.")
        q = q.where(Location.id == user.location_id)
    rows = db.scalars(q).all()
    main_id = _main_location_id(db)
    loc_ids = [loc.id for loc in rows]

    bal_by_loc: dict[int, list[StockBalance]] = defaultdict(list)
    if loc_ids:
        for b in db.scalars(select(StockBalance).where(StockBalance.location_id.in_(loc_ids))):
            bal_by_loc[b.location_id].append(b)

    in_transit_by_origin: dict[int, Decimal] = defaultdict(lambda: Decimal("0.00"))
    if loc_ids and user.role != "branch_manager":
        dispatched = db.scalars(
            select(Transfer).where(Transfer.status == "dispatched", Transfer.origin_id.in_(loc_ids))
        ).all()
        if dispatched:
            t_origin = {t.id: t.origin_id for t in dispatched}
            for ln in db.scalars(select(TransferLine).where(TransferLine.transfer_id.in_(list(t_origin.keys())))):
                in_transit_by_origin[t_origin[ln.transfer_id]] += compute_line_value(ln.qty_sent, ln.dispatched_unit_cost or 0)

    out = []
    for loc in rows:
        bals = bal_by_loc.get(loc.id, [])
        stock_val = sum((compute_line_value(b.quantity, b.average_cost) for b in bals), Decimal("0.00"))
        out.append({
            "id": loc.id,
            "name": loc.name,
            "address": loc.address,
            "manager_name": loc.manager_name,
            "phone": loc.phone,
            "is_main": loc.id == main_id,
            "stock_value_ghs": money_float(stock_val),
            "in_transit_value_ghs": None if user.role == "branch_manager" else money_float(in_transit_by_origin.get(loc.id, Decimal("0.00"))),
            "sku_count": sum(1 for b in bals if b.quantity > 0),
        })
    return {"locations": out}


@router.post("/api/locations", dependencies=[Depends(verify_csrf)])
def add_location(payload: dict, user: User = Depends(require_roles("owner")), db: Session = Depends(get_db)):
    name = clean_str(payload.get("name"), "Location name", required=True, max_len=160)
    address = clean_str(payload.get("address"), "Address", max_len=255)
    manager_name = clean_str(payload.get("manager_name"), "Manager name", max_len=160)
    phone = clean_str(payload.get("phone"), "Phone", max_len=40)
    if db.scalar(select(Location).where(func.lower(Location.name) == name.lower())):
        raise HTTPException(409, "Location name already exists.")
    loc = Location(name=name, address=address, manager_name=manager_name, phone=phone)
    db.add(loc)
    db.flush()
    record_event(db, user.id, "location_created", "location", loc.id, {"name": loc.name})
    db.commit()
    return {"id": loc.id}


@router.get("/api/items")
def list_items(location_id: int | None = None, q: str | None = None, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role == "branch_manager":
        if user.location_id is None:
            raise HTTPException(403, "Your account is not assigned to a branch.")
        location_id = user.location_id

    items_stmt = select(Item).where(Item.active.is_(True))
    search_term = clean_str(q, "Search", max_len=120).lower() if q else ""
    if search_term:
        like_term = f"%{search_term}%"
        items_stmt = items_stmt.where(or_(func.lower(Item.name).like(like_term), func.lower(Item.sku).like(like_term), func.lower(Item.category).like(like_term)))
    all_items = db.scalars(items_stmt.order_by(Item.name)).all()
    bal_q = select(StockBalance)
    if location_id:
        bal_q = bal_q.where(StockBalance.location_id == location_id)
    bal_by_item: dict[int, list[StockBalance]] = defaultdict(list)
    for b in db.scalars(bal_q):
        bal_by_item[b.item_id].append(b)

    in_transit_by_item: dict[int, Decimal] = defaultdict(lambda: Decimal("0.00"))
    if user.role != "branch_manager":
        dispatched_q = select(Transfer.id).where(Transfer.status == "dispatched")
        if location_id:
            dispatched_q = dispatched_q.where(Transfer.origin_id == location_id)
        dispatched_ids = db.scalars(dispatched_q).all()
        if dispatched_ids:
            for ln in db.scalars(select(TransferLine).where(TransferLine.transfer_id.in_(dispatched_ids))):
                in_transit_by_item[ln.item_id] += quantize_qty(ln.qty_sent)

    items = []
    for item in all_items:
        bals = bal_by_item.get(item.id, [])
        total_qty_dec = sum((quantize_qty(b.quantity) for b in bals), Decimal("0"))
        total_val_dec = sum((compute_line_value(b.quantity, b.average_cost) for b in bals), Decimal("0.00"))
        in_transit_qty = qty_float(in_transit_by_item.get(item.id, Decimal("0")))
        weighted_cost = money_float((total_val_dec / total_qty_dec) if total_qty_dec > 0 else quantize_money(item.unit_cost_ghs))
        exp_status, days_to_expiry = expiry_status_for_date(item.expiry_date)
        total_qty = qty_float(total_qty_dec)
        items.append({
            "id": item.id,
            "sku": item.sku,
            "name": item.name,
            "unit": item.unit,
            "category": item.category,
            "unit_cost_ghs": weighted_cost,
            "reorder_point": float(item.reorder_point),
            "batch_no": item.batch_no,
            "expiry_date": item.expiry_date,
            "expiry_status": exp_status,
            "days_to_expiry": days_to_expiry,
            "total_available": total_qty,
            "total_in_transit": in_transit_qty,
            "total_value_ghs": money_float(total_val_dec),
            "low_stock": bool(item.reorder_point > 0 and total_qty <= item.reorder_point),
            "balances": {str(b.location_id): float(b.quantity) for b in bals},
            "balance_costs": {str(b.location_id): money_float(b.average_cost) for b in bals},
        })
    return {"items": items}


@router.get("/api/items/export")
def export_items_csv(user: User = Depends(require_roles("owner", "dispatcher")), db: Session = Depends(get_db)):
    data = list_items(user=user, db=db)["items"]
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["sku", "name", "unit", "category", "unit_cost_ghs", "reorder_point", "available_qty", "batch_no", "expiry_date"])
    for row in data:
        writer.writerow([
            csv_safe(row["sku"]),
            csv_safe(row["name"]),
            csv_safe(row["unit"]),
            csv_safe(row["category"]),
            f"{row['unit_cost_ghs']:.2f}",
            row["reorder_point"],
            row["total_available"],
            csv_safe(row["batch_no"]),
            csv_safe(row["expiry_date"]),
        ])
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=stow-items.csv"},
    )


@router.post("/api/items/import", dependencies=[Depends(verify_csrf)])
def import_items_csv(payload: dict, user: User = Depends(require_roles("owner", "dispatcher")), db: Session = Depends(get_db)):
    raw_csv = payload.get("csv") or ""
    if not isinstance(raw_csv, str):
        raise HTTPException(400, "CSV payload must be text.")
    if len(raw_csv) > 2_000_000:
        raise HTTPException(400, "CSV payload exceeds maximum size (2 MB).")
    text_body = raw_csv.lstrip("\ufeff").strip()
    if not text_body:
        raise HTTPException(400, "CSV payload is empty.")

    reader = csv.DictReader(io.StringIO(text_body))
    if not reader.fieldnames:
        raise HTTPException(400, "CSV header row is required.")

    main_id = _main_location_id(db)
    existing_skus = {s.upper() for s in db.scalars(select(Item.sku))}
    seen_in_file: set[str] = set()
    created = 0
    skipped = 0

    for idx, raw_row in enumerate(reader, start=2):
        if idx > 5002:
            raise HTTPException(400, "CSV import is limited to 5,000 rows per upload.")
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in raw_row.items() if k is not None}
        name = clean_str(row.get("name"), f"Row {idx} name", max_len=180)
        if not name:
            skipped += 1
            continue
        sku = (clean_str(row.get("sku"), f"Row {idx} SKU", max_len=80) or f"SKU-{uuid4().hex[:8]}").upper()
        if sku in existing_skus or sku in seen_in_file:
            skipped += 1
            continue
        seen_in_file.add(sku)
        unit = clean_str(row.get("unit") or "unit", f"Row {idx} unit", max_len=40) or "unit"
        category = clean_str(row.get("category"), f"Row {idx} category", max_len=100)
        cost = money_float(finite_number(row.get("unit_cost_ghs") or 0, f"Row {idx} unit cost", minimum=0))
        reorder = finite_number(row.get("reorder_point") or 0, f"Row {idx} reorder point", minimum=0)
        qty = qty_float(finite_number(row.get("available_qty") or 0, f"Row {idx} available quantity", minimum=0))
        batch_no = clean_str(row.get("batch_no"), f"Row {idx} batch number", max_len=100)
        expiry_date = validate_iso_date(row.get("expiry_date"), f"Row {idx} expiry date")

        item = Item(
            sku=sku,
            name=name,
            unit=unit,
            category=category,
            unit_cost_ghs=cost,
            reorder_point=reorder,
            batch_no=batch_no,
            expiry_date=expiry_date,
        )
        db.add(item)
        db.flush()
        if qty > 0 and main_id:
            db.add(StockBalance(item_id=item.id, location_id=main_id, quantity=qty, average_cost=cost))
            db.add(StockMovement(
                item_id=item.id,
                location_id=main_id,
                movement_type="stock_in",
                quantity=qty,
                unit_cost_ghs=cost,
                total_value_ghs=money_float(compute_line_value(qty, cost)),
                reason="CSV initial stock import",
                reference=sku,
                created_by=user.id,
            ))
        created += 1

    record_event(db, user.id, "items_imported", "item", "bulk", {"created": created, "skipped": skipped})
    db.commit()
    return {"created": created, "skipped": skipped}


@router.post("/api/items", dependencies=[Depends(verify_csrf)])
def add_item(payload: dict, user: User = Depends(require_roles("owner", "dispatcher")), db: Session = Depends(get_db)):
    name = clean_str(payload.get("name"), "Item name", required=True, max_len=180)
    sku = (clean_str(payload.get("sku"), "SKU", max_len=80) or f"SKU-{uuid4().hex[:8]}").upper()
    unit = clean_str(payload.get("unit") or "unit", "Unit", required=True, max_len=40)
    category = clean_str(payload.get("category"), "Category", max_len=100)
    batch_no = clean_str(payload.get("batch_no"), "Batch number", max_len=100)
    expiry_date = validate_iso_date(payload.get("expiry_date"), "Expiry date")
    cost = money_float(finite_number(payload.get("unit_cost_ghs", 0), "Unit cost", minimum=0))
    reorder = finite_number(payload.get("reorder_point", 0), "Reorder point", minimum=0)
    initial_stock = qty_float(finite_number(payload.get("initial_stock", 0), "Initial stock", minimum=0))

    if db.scalar(select(Item).where(func.lower(Item.sku) == sku.lower())):
        raise HTTPException(409, "SKU already exists.")

    item = Item(
        sku=sku,
        name=name,
        unit=unit,
        category=category,
        unit_cost_ghs=cost,
        reorder_point=reorder,
        batch_no=batch_no,
        expiry_date=expiry_date,
    )
    db.add(item)
    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409, "SKU already exists.") from exc

    main_id = _main_location_id(db)
    if initial_stock > 0 and main_id:
        db.add(StockBalance(item_id=item.id, location_id=main_id, quantity=initial_stock, average_cost=cost))
        db.add(StockMovement(
            item_id=item.id,
            location_id=main_id,
            movement_type="stock_in",
            quantity=initial_stock,
            unit_cost_ghs=cost,
            total_value_ghs=money_float(compute_line_value(initial_stock, cost)),
            reason="Initial opening stock",
            reference=sku,
            created_by=user.id,
        ))
    record_event(db, user.id, "item_created", "item", item.id, {"sku": item.sku, "initial_stock": initial_stock})
    db.commit()
    return {"id": item.id}


@router.post("/api/items/{item_id}", dependencies=[Depends(verify_csrf)])
def update_item(item_id: int, payload: dict, user: User = Depends(require_roles("owner", "dispatcher")), db: Session = Depends(get_db)):
    item = db.scalar(select(Item).where(Item.id == item_id).with_for_update())
    if not item or not item.active:
        raise HTTPException(404, "Item not found.")
    if "name" in payload:
        item.name = clean_str(payload["name"], "Item name", required=True, max_len=180)
    if "unit" in payload:
        item.unit = clean_str(payload["unit"], "Unit", required=True, max_len=40)
    if "category" in payload:
        item.category = clean_str(payload["category"], "Category", max_len=100)
    if "batch_no" in payload:
        item.batch_no = clean_str(payload["batch_no"], "Batch number", max_len=100)
    if "expiry_date" in payload:
        item.expiry_date = validate_iso_date(payload["expiry_date"], "Expiry date")
    if "reorder_point" in payload:
        item.reorder_point = finite_number(payload["reorder_point"], "Reorder point", minimum=0)
    record_event(db, user.id, "item_updated", "item", item.id)
    db.commit()
    return {"ok": True}


@router.post("/api/stock-in", dependencies=[Depends(verify_csrf)])
def stock_in(
    payload: dict,
    request: Request,
    user: User = Depends(require_roles("owner", "dispatcher")),
    db: Session = Depends(get_db),
):
    item_id = positive_int(payload.get("item_id"), "Item ID")
    location_id = positive_int(payload.get("location_id"), "Location ID")
    qty = qty_float(finite_number(payload.get("quantity", 0), "Quantity", minimum=0))
    if qty <= 0:
        raise HTTPException(400, "Quantity must be greater than zero.")
    note = clean_str(payload.get("note"), "Note", max_len=255)
    batch_no = clean_str(payload.get("batch_no"), "Batch number", max_len=100)
    expiry_date = validate_iso_date(payload.get("expiry_date"), "Expiry date")

    item = db.scalar(select(Item).where(Item.id == item_id).with_for_update())
    loc = db.get(Location, location_id)
    if not item or not item.active or not loc or not loc.active:
        raise HTTPException(404, "Item or location not found.")

    if batch_no:
        item.batch_no = batch_no
    if expiry_date:
        item.expiry_date = expiry_date

    raw_cost = payload.get("unit_cost_ghs")
    if raw_cost is None or (isinstance(raw_cost, str) and not raw_cost.strip()):
        incoming_cost = money_float(item.unit_cost_ghs)
    else:
        incoming_cost = money_float(finite_number(raw_cost, "Incoming unit cost", minimum=0))

    idempotency_key = clean_str(request.headers.get("Idempotency-Key"), "Idempotency key", max_len=100)
    if idempotency_key:
        existing = db.scalar(select(StockMovement).where(StockMovement.idempotency_key == idempotency_key))
        if existing:
            same_request = (existing.created_by == user.id and existing.movement_type == "stock_in" and existing.item_id == item.id and existing.location_id == loc.id and quantize_qty(existing.quantity) == quantize_qty(qty) and (raw_cost is None or (isinstance(raw_cost, str) and not raw_cost.strip()) or money_float(existing.unit_cost_ghs) == incoming_cost) and existing.reason == (note or "Supplier stock receipt") and (not batch_no or existing.reference == batch_no))
            if not same_request:
                raise HTTPException(409, "This offline draft identifier was already used for a different transaction.")
            current_balance = db.scalar(select(StockBalance).where(StockBalance.item_id == item.id, StockBalance.location_id == loc.id))
            return {"ok": True, "quantity": current_balance.quantity if current_balance else 0, "average_cost": current_balance.average_cost if current_balance else incoming_cost, "replayed": True}

    bal = db.scalar(
        select(StockBalance)
        .where(StockBalance.item_id == item.id, StockBalance.location_id == loc.id)
        .with_for_update()
    )
    if not bal:
        bal = StockBalance(item_id=item.id, location_id=loc.id, quantity=0, average_cost=0)
        db.add(bal)
        db.flush()

    new_avg = compute_weighted_average_cost(bal.quantity, bal.average_cost, qty, incoming_cost)
    bal.average_cost = new_avg
    bal.quantity = quantize_qty(bal.quantity) + quantize_qty(qty)

    mv_total = money_float(compute_line_value(qty, incoming_cost))
    db.add(StockMovement(
        item_id=item.id,
        location_id=loc.id,
        movement_type="stock_in",
        quantity=quantize_qty(qty),
        unit_cost_ghs=quantize_money(incoming_cost),
        total_value_ghs=quantize_money(mv_total),
        reason=note or "Supplier stock receipt",
        reference=batch_no or item.batch_no,
        created_by=user.id,
        idempotency_key=idempotency_key or None,
    ))
    record_event(
        db,
        user.id,
        "stock_received",
        "stock",
        f"{item.id}:{loc.id}",
        {"quantity": qty, "unit_cost_ghs": incoming_cost, "note": note, "batch_no": batch_no or item.batch_no},
    )
    db.commit()
    return {"ok": True, "quantity": bal.quantity, "average_cost": bal.average_cost}


@router.post("/api/stock-out", dependencies=[Depends(verify_csrf)])
def stock_out(
    payload: dict,
    request: Request,
    user: User = Depends(require_roles("owner", "dispatcher", "branch_manager")),
    db: Session = Depends(get_db),
):
    """Record daily branch sales, kitchen usage, or wastage/spoilage deductions."""
    item_id = positive_int(payload.get("item_id"), "Item ID")
    raw_loc = payload.get("location_id")
    if user.role == "branch_manager":
        if user.location_id is None:
            raise HTTPException(403, "Your account is not assigned to a branch.")
        if raw_loc is not None and str(raw_loc).strip() != "":
            requested_loc = positive_int(raw_loc, "Location ID")
            if requested_loc != user.location_id:
                raise HTTPException(403, "Branch managers can only deduct stock from their assigned branch.")
        location_id = user.location_id
    else:
        location_id = positive_int(raw_loc, "Location ID")

    qty = qty_float(finite_number(payload.get("quantity", 0), "Quantity", minimum=0))
    if qty <= 0:
        raise HTTPException(400, "Quantity must be greater than zero.")

    mv_type = clean_str(payload.get("movement_type") or "stock_out", "Movement type", required=True, max_len=40).lower()
    if mv_type not in {"stock_out", "wastage"}:
        raise HTTPException(400, "Movement type must be 'stock_out' or 'wastage'.")

    reason = clean_str(payload.get("reason") or payload.get("note"), "Reason", max_len=255)
    if mv_type == "wastage" and len(reason) < 3:
        raise HTTPException(400, "Provide a brief reason for wastage or spoilage.")
    reference = clean_str(payload.get("reference"), "Reference", max_len=120)
    idempotency_key = clean_str(request.headers.get("Idempotency-Key"), "Idempotency key", max_len=100)

    if idempotency_key:
        existing = db.scalar(select(StockMovement).where(StockMovement.idempotency_key == idempotency_key))
        if existing:
            expected_reason = reason or ("Daily sales / usage" if mv_type == "stock_out" else "Wastage / spoilage")
            same_request = (existing.created_by == user.id and existing.movement_type == mv_type and existing.item_id == item_id and existing.location_id == location_id and quantize_qty(existing.quantity) == quantize_qty(qty) and existing.reason == expected_reason and (not reference or existing.reference == reference))
            if not same_request:
                raise HTTPException(409, "This offline draft identifier was already used for a different transaction.")
            current_balance = db.scalar(select(StockBalance).where(StockBalance.item_id == item_id, StockBalance.location_id == location_id))
            return {"ok": True, "movement_id": existing.id, "available_qty": current_balance.quantity if current_balance else 0, "quantity_remaining": current_balance.quantity if current_balance else 0, "unit_cost_ghs": existing.unit_cost_ghs, "total_value_ghs": existing.total_value_ghs, "replayed": True}

    item = db.scalar(select(Item).where(Item.id == item_id).with_for_update())
    loc = db.get(Location, location_id)
    if not item or not item.active or not loc or not loc.active:
        raise HTTPException(404, "Item or location not found.")

    bal = db.scalar(
        select(StockBalance)
        .where(StockBalance.item_id == item.id, StockBalance.location_id == loc.id)
        .with_for_update()
    )
    current_qty = quantize_qty(bal.quantity if bal else 0)
    deduct_qty = quantize_qty(qty)
    if not bal or current_qty < deduct_qty:
        raise HTTPException(409, f"Insufficient available stock at {loc.name} ({qty_float(current_qty)} available).")

    unit_cost = money_float(bal.average_cost or item.unit_cost_ghs)
    total_val = money_float(compute_line_value(deduct_qty, unit_cost))
    bal.quantity = current_qty - deduct_qty

    mv = StockMovement(
        item_id=item.id,
        location_id=loc.id,
        movement_type=mv_type,
        quantity=quantize_qty(qty),
        unit_cost_ghs=quantize_money(unit_cost),
        total_value_ghs=quantize_money(total_val),
        reason=reason or ("Daily sales / usage" if mv_type == "stock_out" else "Wastage / spoilage"),
        reference=reference,
        created_by=user.id,
        idempotency_key=idempotency_key or None,
    )
    db.add(mv)
    db.flush()
    record_event(
        db,
        user.id,
        "stock_wastage" if mv_type == "wastage" else "stock_out_recorded",
        "stock",
        f"{item.id}:{loc.id}",
        {"movement_type": mv_type, "quantity": qty, "unit_cost_ghs": unit_cost, "total_value_ghs": total_val, "reason": mv.reason},
    )
    db.commit()
    return {
        "ok": True,
        "movement_id": mv.id,
        "available_qty": bal.quantity,
        "quantity_remaining": bal.quantity,
        "unit_cost_ghs": unit_cost,
        "total_value_ghs": total_val,
    }


@router.get("/api/movements")
def list_movements(
    location_id: int | None = None,
    movement_type: str | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    q = select(StockMovement).order_by(StockMovement.id.desc()).limit(150)
    if user.role == "branch_manager":
        if user.location_id is None:
            raise HTTPException(403, "Your account is not assigned to a branch.")
        q = q.where(StockMovement.location_id == user.location_id)
    elif location_id:
        q = q.where(StockMovement.location_id == location_id)
    if movement_type and movement_type.strip():
        q = q.where(StockMovement.movement_type == movement_type.strip().lower())

    rows = db.scalars(q).all()
    item_ids = {r.item_id for r in rows}
    loc_ids = {r.location_id for r in rows}
    user_ids = {r.created_by for r in rows if r.created_by is not None}

    items_map = {it.id: it for it in db.scalars(select(Item).where(Item.id.in_(item_ids)))} if item_ids else {}
    locs_map = {loc.id: loc.name for loc in db.scalars(select(Location).where(Location.id.in_(loc_ids)))} if loc_ids else {}
    users_map = {u.id: u.full_name for u in db.scalars(select(User).where(User.id.in_(user_ids)))} if user_ids else {}

    return {
        "movements": [
            {
                "id": r.id,
                "item_id": r.item_id,
                "sku": items_map[r.item_id].sku if r.item_id in items_map else "",
                "item_name": items_map[r.item_id].name if r.item_id in items_map else f"Item #{r.item_id}",
                "unit": items_map[r.item_id].unit if r.item_id in items_map else "unit",
                "location_id": r.location_id,
                "location_name": locs_map.get(r.location_id, ""),
                "movement_type": r.movement_type,
                "quantity": float(r.quantity),
                "unit_cost_ghs": money_float(r.unit_cost_ghs),
                "total_value_ghs": money_float(r.total_value_ghs),
                "reason": r.reason,
                "note": r.reason,
                "reference": r.reference,
                "actor_name": users_map.get(r.created_by, "") if r.created_by else "",
                "created_by_name": users_map.get(r.created_by, "") if r.created_by else "",
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]
    }
