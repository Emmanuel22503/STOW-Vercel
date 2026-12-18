from collections import defaultdict
from decimal import Decimal
import hashlib
import hmac
import json
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.api.deps import current_user, require_roles, verify_csrf
from backend.api.routers.inventory import branch_location_filter
from backend.core.audit import record_event
from backend.core.database import get_db
from backend.models.entities import (
    AuditEvent,
    Item,
    Location,
    StockBalance,
    StockMovement,
    Transfer,
    TransferLine,
    User,
    Variance,
    utcnow,
)
from backend.services.inventory import (
    clean_str,
    compute_line_value,
    compute_weighted_average_cost,
    finite_number,
    generate_short_handoff_code,
    money_float,
    positive_int,
    qty_float,
    quantize_qty,
)

router = APIRouter(tags=["transfers"])


def _is_blinded_for_viewer(t: Transfer, viewer: User) -> bool:
    return (
        t.status == "dispatched"
        and viewer.role == "branch_manager"
        and viewer.location_id == t.dest_id
    )


def _compute_transfer_loss(lines: list[TransferLine]) -> float:
    loss = Decimal("0.00")
    for ln in lines:
        if ln.qty_received is not None:
            shortage = quantize_qty(ln.qty_sent) - quantize_qty(ln.qty_received)
            if shortage > 0:
                loss += compute_line_value(shortage, ln.dispatched_unit_cost or 0)
    return money_float(loss)


def transfer_dict(db: Session, t: Transfer, viewer: User) -> dict:
    is_blinded = _is_blinded_for_viewer(t, viewer)
    raw_lines = db.scalars(
        select(TransferLine).where(TransferLine.transfer_id == t.id).order_by(TransferLine.item_id.asc())
    ).all()
    item_ids = [ln.item_id for ln in raw_lines]
    items_map = {it.id: it for it in db.scalars(select(Item).where(Item.id.in_(item_ids)))} if item_ids else {}

    lines = []
    total_val_dec = Decimal("0.00")
    for ln in raw_lines:
        item = items_map.get(ln.item_id)
        sku = item.sku if item else ""
        name = item.name if item else f"Item #{ln.item_id}"
        unit = item.unit if item else "unit"
        sent = float(ln.qty_sent)
        counted = float(ln.qty_received) if ln.qty_received is not None else None
        unit_cost = money_float(ln.dispatched_unit_cost or 0)
        line_val = compute_line_value(sent, unit_cost)
        total_val_dec += line_val
        variance_qty = qty_float(quantize_qty(counted) - quantize_qty(sent)) if counted is not None else None

        if is_blinded:
            lines.append({
                "item_id": ln.item_id,
                "sku": sku,
                "name": name,
                "unit": unit,
                "qty": None,
                "qty_sent": None,
                "sent_qty": None,
                "dispatched_unit_cost": None,
                "qty_received": None,
                "counted_qty": None,
                "variance_qty": None,
            })
        else:
            lines.append({
                "item_id": ln.item_id,
                "sku": sku,
                "name": name,
                "unit": unit,
                "qty": sent,
                "qty_sent": sent,
                "sent_qty": sent,
                "dispatched_unit_cost": unit_cost,
                "qty_received": counted,
                "counted_qty": counted,
                "variance_qty": variance_qty,
            })

    origin = db.get(Location, t.origin_id)
    dest = db.get(Location, t.dest_id)
    creator = db.get(User, t.created_by)
    receiver = db.get(User, t.received_by) if t.received_by else None
    var_row = db.scalar(select(Variance).where(Variance.transfer_id == t.id))
    resolver = db.get(User, var_row.resolved_by) if (var_row and var_row.resolved_by) else None
    created_iso = t.created_at.isoformat() if t.created_at else None

    return {
        "id": t.id,
        "waybill_no": t.waybill_no,
        "origin_id": t.origin_id,
        "origin_name": origin.name if origin else "",
        "dest_id": t.dest_id,
        "dest_name": dest.name if dest else "",
        "driver_name": t.driver_name,
        "vehicle_plate": t.vehicle_plate,
        "status": t.status,
        "blinded": is_blinded,
        "created_by_name": creator.full_name if creator else "",
        "received_by_name": receiver.full_name if receiver else "",
        "created_at": created_iso,
        "dispatched_at": created_iso,
        "received_at": t.received_at.isoformat() if t.received_at else None,
        "total_value_ghs": None if is_blinded else money_float(total_val_dec),
        "total_loss_ghs": 0.0 if is_blinded else _compute_transfer_loss(raw_lines),
        "variance_id": var_row.id if var_row else None,
        "variance_status": var_row.status if var_row else None,
        "resolution_action": var_row.resolution_action if var_row else "",
        "override_reason": var_row.resolution_reason if var_row else "",
        "override_by_name": resolver.full_name if resolver else "",
        "lines": lines,
        "items": lines,
    }


@router.get("/api/transfers")
def list_transfers(user: User = Depends(current_user), db: Session = Depends(get_db)):
    q = branch_location_filter(select(Transfer).order_by(Transfer.id.desc()), user)
    return {"transfers": [transfer_dict(db, t, user) for t in db.scalars(q)]}


@router.post("/api/transfers", dependencies=[Depends(verify_csrf)])
def create_transfer(payload: dict, user: User = Depends(require_roles("owner", "dispatcher")), db: Session = Depends(get_db)):
    origin_id = positive_int(payload.get("origin_id"), "Origin location")
    dest_id = positive_int(payload.get("dest_id"), "Destination location")
    if origin_id == dest_id:
        raise HTTPException(400, "Origin and destination must be different.")
    origin = db.get(Location, origin_id)
    dest = db.get(Location, dest_id)
    if not origin or not origin.active or not dest or not dest.active:
        raise HTTPException(404, "Origin or destination location not found.")

    driver_name = clean_str(payload.get("driver_name"), "Driver name", max_len=160)
    vehicle_plate = clean_str(payload.get("vehicle_plate"), "Vehicle plate", max_len=50)

    raw_lines = payload.get("lines") or payload.get("items") or []
    if not isinstance(raw_lines, list) or not raw_lines:
        raise HTTPException(400, "Add at least one item.")

    aggregated: dict[int, Decimal] = {}
    for line in raw_lines:
        if not isinstance(line, dict):
            raise HTTPException(400, "Each transfer line must be an object.")
        item_id = positive_int(line.get("item_id"), "Item ID")
        qty = quantize_qty(finite_number(line.get("qty", 0), "Transfer quantity", minimum=0))
        if qty <= 0:
            raise HTTPException(400, "Quantity must be greater than zero.")
        aggregated[item_id] = aggregated.get(item_id, Decimal("0")) + qty

    sorted_item_ids = sorted(aggregated.keys())
    items_map = {
        it.id: it
        for it in db.scalars(select(Item).where(Item.id.in_(sorted_item_ids), Item.active.is_(True)))
    }
    missing_items = [iid for iid in sorted_item_ids if iid not in items_map]
    if missing_items:
        raise HTTPException(404, "One or more selected items are unavailable.")

    transfer = Transfer(
        waybill_no=f"WB-{uuid4().hex[:8].upper()}",
        origin_id=origin_id,
        dest_id=dest_id,
        driver_name=driver_name,
        vehicle_plate=vehicle_plate,
        handoff_code=generate_short_handoff_code(6),
        created_by=user.id,
        status="dispatched",
        blinded=True,
    )
    db.add(transfer)
    db.flush()

    for item_id in sorted_item_ids:
        qty_dec = aggregated[item_id]
        bal = db.scalar(
            select(StockBalance)
            .where(StockBalance.item_id == item_id, StockBalance.location_id == origin_id)
            .with_for_update()
        )
        avail_dec = quantize_qty(bal.quantity if bal else 0)
        if not bal or avail_dec < qty_dec:
            raise HTTPException(409, f"Insufficient stock for {items_map[item_id].name}.")
        dispatched_cost = money_float(bal.average_cost or items_map[item_id].unit_cost_ghs)
        bal.quantity = avail_dec - qty_dec
        db.add(TransferLine(
            transfer_id=transfer.id,
            item_id=item_id,
            qty_sent=qty_dec,
            dispatched_unit_cost=dispatched_cost,
        ))

    record_event(
        db,
        user.id,
        "transfer_dispatched",
        "transfer",
        transfer.id,
        {"waybill_no": transfer.waybill_no, "origin_id": origin_id, "dest_id": dest_id},
    )
    db.commit()
    return {"id": transfer.id, "waybill_no": transfer.waybill_no, "handoff_code": transfer.handoff_code}


@router.get("/api/transfers/{transfer_id}")
def get_transfer(transfer_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    t = db.get(Transfer, transfer_id)
    if not t:
        raise HTTPException(404, "Transfer not found.")
    if user.role == "branch_manager" and (user.location_id is None or user.location_id not in (t.origin_id, t.dest_id)):
        raise HTTPException(403, "Access denied.")
    d = transfer_dict(db, t, user)
    can_view_handoff = user.role in ("owner", "dispatcher") or (
        user.role == "branch_manager" and user.location_id == t.dest_id and t.status == "dispatched"
    )
    d["handoff_code"] = t.handoff_code if can_view_handoff else ""
    return d


@router.post("/api/transfers/{transfer_id}/receive", dependencies=[Depends(verify_csrf)])
def receive_transfer(
    transfer_id: int,
    payload: dict,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    t = db.scalar(select(Transfer).where(Transfer.id == transfer_id).with_for_update())
    if not t:
        raise HTTPException(404, "Transfer not found.")
    receipt_key = clean_str(request.headers.get("Idempotency-Key"), "Idempotency key", max_len=100)
    if user.role == "branch_manager" and user.location_id != t.dest_id:
        raise HTTPException(403, "Only the destination branch can receive this transfer.")
    if user.role not in {"owner", "dispatcher", "branch_manager"}:
        raise HTTPException(403, "You do not have permission to receive transfers.")
    if t.status != "dispatched":
        if receipt_key and t.receipt_request_key == receipt_key:
            return {"ok": True, "status": t.status, "variance": t.status == "disputed", "replayed": True}
        raise HTTPException(409, "Transfer is not awaiting receipt.")

    supplied_code = clean_str(payload.get("handoff_code"), "Handoff code", max_len=100).upper()
    if not supplied_code or not hmac.compare_digest(supplied_code, t.handoff_code.upper()):
        raise HTTPException(403, "Invalid handoff code.")

    counts = payload.get("counts")
    if not isinstance(counts, dict):
        raise HTTPException(400, "Enter a physical count for every transfer line.")

    transfer_lines = db.scalars(
        select(TransferLine).where(TransferLine.transfer_id == t.id).order_by(TransferLine.item_id.asc())
    ).all()

    parsed_counts: dict[int, Decimal] = {}
    for ln in transfer_lines:
        key = str(ln.item_id)
        if key not in counts:
            raise HTTPException(400, "Enter a physical count for every transfer line.")
        parsed_counts[ln.item_id] = quantize_qty(finite_number(counts[key], "Received count", minimum=0))

    discrepancies = []
    for ln in transfer_lines:
        count_dec = parsed_counts[ln.item_id]
        sent_dec = quantize_qty(ln.qty_sent)
        ln.qty_received = count_dec
        if count_dec != sent_dec:
            discrepancies.append({
                "item_id": ln.item_id,
                "sent": float(ln.qty_sent),
                "received": qty_float(count_dec),
                "dispatched_unit_cost": money_float(ln.dispatched_unit_cost),
            })
        else:
            db.scalar(select(Item.id).where(Item.id == ln.item_id).with_for_update())
            bal = db.scalar(
                select(StockBalance)
                .where(StockBalance.item_id == ln.item_id, StockBalance.location_id == t.dest_id)
                .with_for_update()
            )
            if not bal:
                bal = StockBalance(item_id=ln.item_id, location_id=t.dest_id, quantity=0, average_cost=0)
                db.add(bal)
                db.flush()
            new_avg = compute_weighted_average_cost(bal.quantity, bal.average_cost, count_dec, ln.dispatched_unit_cost)
            bal.average_cost = new_avg
            bal.quantity = quantize_qty(bal.quantity) + count_dec

    t.status = "disputed" if discrepancies else "verified"
    t.received_at = utcnow()
    t.received_by = user.id
    t.receipt_request_key = receipt_key or None

    existing_var = db.scalar(select(Variance).where(Variance.transfer_id == t.id).with_for_update())
    if discrepancies:
        if existing_var:
            existing_var.summary = json.dumps(discrepancies)
            existing_var.status = "open"
            existing_var.resolved_by = None
            existing_var.resolved_at = None
            existing_var.resolution_reason = ""
            existing_var.resolution_action = ""
        else:
            db.add(Variance(transfer_id=t.id, summary=json.dumps(discrepancies)))
    elif existing_var and existing_var.status == "recount_requested":
        existing_var.status = "resolved"
        existing_var.resolution_action = "recount_verified"

    record_event(db, user.id, "transfer_received", "transfer", t.id, {"status": t.status, "discrepancies": discrepancies})
    db.commit()
    return {"ok": True, "status": t.status, "variance": bool(discrepancies)}


@router.get("/api/variances")
def list_variances(user: User = Depends(current_user), db: Session = Depends(get_db)):
    q = select(Variance).order_by(Variance.id.desc())
    if user.role == "branch_manager":
        if user.location_id is None:
            raise HTTPException(403, "Your account is not assigned to a branch.")
        q = q.join(Transfer, Variance.transfer_id == Transfer.id).where(
            (Transfer.origin_id == user.location_id) | (Transfer.dest_id == user.location_id)
        )
    var_rows = db.scalars(q).all()
    if not var_rows:
        return {"variances": []}

    transfer_ids = [v.transfer_id for v in var_rows]
    transfers_map = {tr.id: tr for tr in db.scalars(select(Transfer).where(Transfer.id.in_(transfer_ids)))}
    loc_ids = set()
    for tr in transfers_map.values():
        loc_ids.add(tr.origin_id)
        loc_ids.add(tr.dest_id)
    locs_map = {loc.id: loc.name for loc in db.scalars(select(Location).where(Location.id.in_(loc_ids)))} if loc_ids else {}

    resolver_ids = {v.resolved_by for v in var_rows if v.resolved_by is not None}
    resolvers_map = {u.id: u.full_name for u in db.scalars(select(User).where(User.id.in_(resolver_ids)))} if resolver_ids else {}

    lines_by_transfer: dict[int, list[TransferLine]] = defaultdict(list)
    for ln in db.scalars(select(TransferLine).where(TransferLine.transfer_id.in_(transfer_ids))):
        lines_by_transfer[ln.transfer_id].append(ln)

    out = []
    for v in var_rows:
        tr = transfers_map.get(v.transfer_id)
        loss_ghs = _compute_transfer_loss(lines_by_transfer.get(v.transfer_id, []))
        out.append({
            "id": v.id,
            "transfer_id": v.transfer_id,
            "summary": v.summary,
            "status": v.status,
            "resolution_action": v.resolution_action or "",
            "resolved_by_name": resolvers_map.get(v.resolved_by, "") if v.resolved_by else "",
            "resolution_reason": v.resolution_reason,
            "waybill_no": tr.waybill_no if tr else "",
            "origin_name": locs_map.get(tr.origin_id, "") if tr else "",
            "dest_name": locs_map.get(tr.dest_id, "") if tr else "",
            "total_loss_ghs": loss_ghs,
            "override_reason": v.resolution_reason,
        })
    return {"variances": out}


@router.post("/api/variances/{variance_id}/resolve", dependencies=[Depends(verify_csrf)])
def resolve_variance(
    variance_id: int,
    payload: dict,
    user: User = Depends(require_roles("owner")),
    db: Session = Depends(get_db),
):
    v = db.scalar(select(Variance).where(Variance.id == variance_id).with_for_update())
    if not v or v.status != "open":
        raise HTTPException(404, "Pending variance not found.")

    reason = clean_str(payload.get("reason"), "Resolution reason", required=True, max_len=1000)
    if len(reason) < 4:
        raise HTTPException(400, "Provide a meaningful resolution reason.")

    action = clean_str(payload.get("action") or "write_off_loss", "Resolution action", required=True, max_len=40).lower()
    if action not in {"write_off_loss", "recount_requested"}:
        raise HTTPException(400, "Resolution action must be 'write_off_loss' or 'recount_requested'.")

    t = db.scalar(select(Transfer).where(Transfer.id == v.transfer_id).with_for_update())
    if not t:
        raise HTTPException(404, "Linked transfer not found.")

    lines = db.scalars(
        select(TransferLine).where(TransferLine.transfer_id == t.id).order_by(TransferLine.item_id.asc())
    ).all()

    if action == "write_off_loss":
        # Credit actual physically counted quantity for disputed lines and book shrinkage loss in stock_movements.
        for ln in lines:
            sent_dec = quantize_qty(ln.qty_sent)
            recv_dec = quantize_qty(ln.qty_received if ln.qty_received is not None else 0)
            if recv_dec == sent_dec:
                continue  # Already credited on initial exact-match line receipt
            cost = money_float(ln.dispatched_unit_cost or 0)
            if recv_dec > 0:
                db.scalar(select(Item.id).where(Item.id == ln.item_id).with_for_update())
                bal = db.scalar(
                    select(StockBalance)
                    .where(StockBalance.item_id == ln.item_id, StockBalance.location_id == t.dest_id)
                    .with_for_update()
                )
                if not bal:
                    bal = StockBalance(item_id=ln.item_id, location_id=t.dest_id, quantity=0, average_cost=0)
                    db.add(bal)
                    db.flush()
                new_avg = compute_weighted_average_cost(bal.quantity, bal.average_cost, recv_dec, cost)
                bal.average_cost = new_avg
                bal.quantity = quantize_qty(bal.quantity) + recv_dec
            diff_dec = sent_dec - recv_dec
            if diff_dec > 0:
                db.add(StockMovement(
                    item_id=ln.item_id,
                    location_id=t.dest_id,
                    movement_type="write_off_loss",
                    quantity=diff_dec,
                    unit_cost_ghs=cost,
                    total_value_ghs=compute_line_value(diff_dec, cost),
                    reason=reason,
                    reference=t.waybill_no,
                    created_by=user.id,
                ))
            elif diff_dec < 0:
                excess = abs(diff_dec)
                db.add(StockMovement(
                    item_id=ln.item_id,
                    location_id=t.dest_id,
                    movement_type="excess_adjustment",
                    quantity=excess,
                    unit_cost_ghs=cost,
                    total_value_ghs=compute_line_value(excess, cost),
                    reason=reason,
                    reference=t.waybill_no,
                    created_by=user.id,
                ))

        v.status = "resolved"
        v.resolution_action = "write_off_loss"
        v.resolved_by = user.id
        v.resolved_at = utcnow()
        v.resolution_reason = reason
        t.status = "overridden"
        record_event(
            db,
            user.id,
            "variance_authorized",
            "variance",
            v.id,
            {"action": "write_off_loss", "reason": reason, "waybill_no": t.waybill_no},
        )
        db.commit()
        return {"ok": True, "action": "write_off_loss", "transfer_status": t.status}

    # action == "recount_requested": reverse any lines that matched on the first pass and re-open blind count
    for ln in lines:
        sent_dec = quantize_qty(ln.qty_sent)
        recv_dec = quantize_qty(ln.qty_received) if ln.qty_received is not None else None
        if recv_dec is not None and recv_dec == sent_dec:
            db.scalar(select(Item.id).where(Item.id == ln.item_id).with_for_update())
            bal = db.scalar(
                select(StockBalance)
                .where(StockBalance.item_id == ln.item_id, StockBalance.location_id == t.dest_id)
                .with_for_update()
            )
            if bal:
                bal.quantity = max(Decimal("0"), quantize_qty(bal.quantity) - sent_dec)
        ln.qty_received = None

    new_handoff = generate_short_handoff_code(6)
    t.status = "dispatched"
    t.received_at = None
    t.received_by = None
    t.receipt_request_key = None
    t.handoff_code = new_handoff

    v.status = "recount_requested"
    v.resolution_action = "recount_requested"
    v.resolved_by = user.id
    v.resolved_at = utcnow()
    v.resolution_reason = reason

    record_event(
        db,
        user.id,
        "variance_recount_requested",
        "variance",
        v.id,
        {"action": "recount_requested", "reason": reason, "waybill_no": t.waybill_no},
    )
    db.commit()
    return {
        "ok": True,
        "action": "recount_requested",
        "transfer_status": t.status,
        "new_handoff_code": new_handoff,
    }


@router.get("/api/audit")
def list_audit(user: User = Depends(require_roles("owner")), db: Session = Depends(get_db)):
    rows = db.scalars(select(AuditEvent).order_by(AuditEvent.id.desc()).limit(200)).all()
    actor_ids = {r.actor_id for r in rows if r.actor_id is not None}
    actors_map = {u.id: u.full_name for u in db.scalars(select(User).where(User.id.in_(actor_ids)))} if actor_ids else {}
    serialized = [
        {
            "id": r.id,
            "actor_id": r.actor_id,
            "actor_name": actors_map.get(r.actor_id, "") if r.actor_id else "System",
            "action": r.action,
            "entity_type": r.entity_type,
            "entity_id": r.entity_id,
            "details": r.details,
            "event_hash": r.event_hash,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]
    return {"logs": serialized, "events": serialized}


@router.get("/api/audit/verify")
def verify_audit(user: User = Depends(require_roles("owner")), db: Session = Depends(get_db)):
    from backend.core.audit import ZERO_HASH

    rows = db.scalars(select(AuditEvent).order_by(AuditEvent.id.asc())).all()
    previous = ZERO_HASH
    for row in rows:
        try:
            payload = json.loads(row.details)
            if (
                not isinstance(payload, dict)
                or payload.get("actor") != row.actor_id
                or payload.get("action") != row.action
                or payload.get("type") != row.entity_type
                or str(payload.get("id")) != str(row.entity_id)
            ):
                return {"valid": False, "broken_id": row.id}
        except (TypeError, ValueError):
            return {"valid": False, "broken_id": row.id}
        if row.previous_hash != previous or hashlib.sha256((previous + row.details).encode()).hexdigest() != row.event_hash:
            return {"valid": False, "broken_id": row.id}
        previous = row.event_hash
    return {"valid": True, "checked": len(rows)}
