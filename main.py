from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
import csv
import hashlib
import hmac
import io
import json
import math
import secrets
import time

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool
from starlette.middleware.sessions import SessionMiddleware

from backend.api.deps import current_user, require_roles, verify_csrf
from backend.core.audit import record_event
from backend.core.config import settings
from backend.core.database import Base, engine, get_db
from backend.core.security import csrf_token, hash_password, verify_password
from backend.models.entities import (
    AppSetting,
    AuditEvent,
    Item,
    Location,
    StockBalance,
    Transfer,
    TransferLine,
    User,
    Variance,
)

_MIGRATIONS_APPLIED = False


def run_pending_migrations() -> None:
    """Run Alembic upgrade head safely once per process (used on Vercel serverless cold starts)."""
    global _MIGRATIONS_APPLIED
    if _MIGRATIONS_APPLIED:
        return
    from alembic import command
    from alembic.config import Config

    project_root = Path(__file__).resolve().parent.parent
    alembic_cfg = Config(str(project_root / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(project_root / "alembic"))

    migrations_url = settings.migrations_database_url
    if migrations_url.startswith("postgresql"):
        lock_engine = create_engine(migrations_url, poolclass=NullPool, future=True)
        try:
            with lock_engine.connect() as conn:
                conn.execute(text("SELECT pg_advisory_lock(:lock_key)"), {"lock_key": 731904223})
                try:
                    command.upgrade(alembic_cfg, "head")
                finally:
                    conn.execute(text("SELECT pg_advisory_unlock(:lock_key)"), {"lock_key": 731904223})
                    conn.commit()
        finally:
            lock_engine.dispose()
    else:
        command.upgrade(alembic_cfg, "head")
    _MIGRATIONS_APPLIED = True


if settings.app_env != "production" and not settings.auto_migrate:
    Base.metadata.create_all(bind=engine)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if settings.auto_migrate:
        run_pending_migrations()
    yield


is_prod = settings.app_env == "production"
app = FastAPI(
    title="STOW API",
    version="1.0.0",
    lifespan=lifespan,
    docs_url=None if is_prod else "/docs",
    redoc_url=None if is_prod else "/redoc",
    openapi_url=None if is_prod else "/openapi.json",
)
app.state.allowed_origins = settings.allowed_origins
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.app_secret_key,
    session_cookie="stow_session",
    max_age=settings.session_ttl_hours * 3600,
    same_site=settings.session_cookie_samesite.strip().lower(),
    https_only=settings.session_cookie_secure,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "X-CSRF-Token"],
)

# Sliding-window login failure tracker (per client IP + identifier)
_LOGIN_ATTEMPTS: dict[str, list[float]] = defaultdict(list)
_LOGIN_WINDOW_SECONDS = 300
_LOGIN_MAX_FAILURES = 10


def reset_login_rate_limits() -> None:
    _LOGIN_ATTEMPTS.clear()


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _check_login_rate_limit(key: str) -> None:
    now = time.monotonic()
    cutoff = now - _LOGIN_WINDOW_SECONDS
    recent = [ts for ts in _LOGIN_ATTEMPTS.get(key, []) if ts >= cutoff]
    _LOGIN_ATTEMPTS[key] = recent
    if len(recent) >= _LOGIN_MAX_FAILURES:
        raise HTTPException(429, "Too many failed sign-in attempts. Wait a few minutes and try again.")


def _record_login_failure(key: str) -> None:
    _LOGIN_ATTEMPTS[key].append(time.monotonic())


def _clear_login_failures(key: str) -> None:
    _LOGIN_ATTEMPTS.pop(key, None)


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    if settings.session_cookie_secure:
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    # Skip restrictive CSP only on local dev Swagger UI routes
    if is_prod or not request.url.path.startswith(("/docs", "/redoc", "/openapi.json")):
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none';",
        )
    return response


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def finite_number(value, field: str, *, minimum: float | None = None) -> float:
    if isinstance(value, bool):
        raise HTTPException(400, f"{field} must be a valid number.")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise HTTPException(400, f"{field} must be a valid number.")
    if not math.isfinite(number):
        raise HTTPException(400, f"{field} must be a finite number.")
    if minimum is not None and number < minimum:
        raise HTTPException(400, f"{field} must be at least {minimum}.")
    return number


def positive_int(value, field: str) -> int:
    if isinstance(value, bool):
        raise HTTPException(400, f"{field} must be a valid integer.")
    if isinstance(value, int):
        num = value
    elif isinstance(value, str):
        s = value.strip()
        if not s or not s.isdigit():
            raise HTTPException(400, f"{field} must be a positive integer.")
        num = int(s)
    elif isinstance(value, float) and math.isfinite(value) and value.is_integer():
        num = int(value)
    else:
        raise HTTPException(400, f"{field} must be a positive integer.")
    if num < 1:
        raise HTTPException(400, f"{field} must be at least 1.")
    return num


def clean_str(value, field: str = "", *, required: bool = False, max_len: int = 255) -> str:
    if value is None:
        cleaned = ""
    elif isinstance(value, (str, int, float)) and not isinstance(value, bool):
        cleaned = str(value).strip()
    else:
        raise HTTPException(400, f"{field or 'Field'} must be text.")
    if required and not cleaned:
        raise HTTPException(400, f"{field or 'Field'} is required.")
    if len(cleaned) > max_len:
        raise HTTPException(400, f"{field or 'Field'} exceeds maximum length of {max_len}.")
    return cleaned


def parse_bool(value, field: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in {"true", "1", "yes"}:
            return True
        if low in {"false", "0", "no"}:
            return False
    raise HTTPException(400, f"{field} must be a boolean value.")


def csv_safe(value) -> str:
    s = "" if value is None else str(value)
    if s and s[0] in ("=", "+", "@", "\t", "\r"):
        return "'" + s
    return s


def branch_location_filter(stmt, user: User, origin_col=Transfer.origin_id, dest_col=Transfer.dest_id):
    if user.role == "branch_manager":
        if user.location_id is None:
            raise HTTPException(403, "Your account is not assigned to a branch.")
        stmt = stmt.where((origin_col == user.location_id) | (dest_col == user.location_id))
    return stmt


def _is_blinded_for_viewer(transfer: Transfer, viewer: User) -> bool:
    return (
        viewer.role == "branch_manager"
        and viewer.location_id == transfer.dest_id
        and transfer.status == "dispatched"
    )


def _compute_transfer_loss(lines: list[TransferLine]) -> float:
    loss = 0.0
    for ln in lines:
        if ln.qty_received is not None and ln.qty_received != ln.qty_sent:
            loss += abs(ln.qty_sent - ln.qty_received) * (ln.dispatched_unit_cost or 0.0)
    return round(loss, 4)


@app.get("/health")
def health(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        raise HTTPException(503, "Database connection unavailable.")
    return {"status": "ok", "service": "stow-api", "database": "ok"}


@app.get("/api/setup/status")
def setup_status(db: Session = Depends(get_db)):
    return {"setup_required": db.scalar(select(func.count(User.id))) == 0}


@app.post("/api/setup", dependencies=[Depends(verify_csrf)])
def setup(payload: dict, request: Request, response: Response, db: Session = Depends(get_db)):
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:lock_key)"), {"lock_key": 731904222})
    if db.scalar(select(func.count(User.id))) > 0:
        raise HTTPException(409, "STOW has already been configured.")

    required = ["business_name", "main_store_name", "owner_name", "owner_username", "owner_pin"]
    if any(not clean_str(payload.get(k)) for k in required):
        raise HTTPException(400, "Complete all required setup fields.")

    owner_pin = str(payload.get("owner_pin") or "")
    if len(owner_pin) < 8:
        raise HTTPException(400, "Use a password of at least 8 characters.")

    business_name = clean_str(payload["business_name"], "Business name", required=True, max_len=160)
    main_store_name = clean_str(payload["main_store_name"], "Main store name", required=True, max_len=160)
    main_store_address = clean_str(payload.get("main_store_address"), "Main store address", max_len=255)
    owner_name = clean_str(payload["owner_name"], "Owner name", required=True, max_len=160)
    owner_username = clean_str(payload["owner_username"], "Owner username", required=True, max_len=80).lower()
    owner_email = clean_str(payload.get("owner_email"), "Owner email", max_len=200).lower() or None
    owner_phone = clean_str(payload.get("owner_phone"), "Owner phone", max_len=40) or None

    loc = Location(name=main_store_name, address=main_store_address)
    db.add(loc)
    db.flush()

    owner = User(
        full_name=owner_name,
        username=owner_username,
        email=owner_email,
        phone=owner_phone,
        password_hash=hash_password(owner_pin),
        role="owner",
    )
    db.add(owner)
    db.flush()
    db.add(AppSetting(key="business_name", value=business_name))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Setup could not be completed because the username, email, or store name is already in use.")
    return {"ok": True}


@app.post("/api/login", dependencies=[Depends(verify_csrf)])
def login(payload: dict, request: Request, db: Session = Depends(get_db)):
    ident = clean_str(payload.get("identifier"), "Username or email", max_len=200).lower()
    password = str(payload.get("password") or "")
    if not ident or not password:
        raise HTTPException(401, "Invalid username or password.")

    rate_key = f"{_client_ip(request)}:{ident}"
    _check_login_rate_limit(rate_key)

    user = db.scalar(
        select(User).where(
            (func.lower(User.username) == ident)
            | ((User.email.is_not(None)) & (func.lower(User.email) == ident))
        )
    )
    if not user or not user.active or not verify_password(password, user.password_hash):
        _record_login_failure(rate_key)
        raise HTTPException(401, "Invalid username or password.")

    _clear_login_failures(rate_key)
    request.session.clear()
    request.session["user_id"] = user.id
    request.session["csrf_token"] = csrf_token()
    record_event(db, user.id, "login", "user", user.id)
    db.commit()
    return {
        "user": {
            "id": user.id,
            "full_name": user.full_name,
            "username": user.username,
            "role": user.role,
            "location_id": user.location_id,
        },
        "csrf_token": request.session["csrf_token"],
    }


@app.post("/api/logout", dependencies=[Depends(verify_csrf)])
def logout(request: Request, db: Session = Depends(get_db)):
    uid = request.session.get("user_id") if hasattr(request, "session") else None
    if uid:
        try:
            record_event(db, int(uid), "logout", "user", int(uid))
            db.commit()
        except Exception:
            db.rollback()
    request.session.clear()
    return {"ok": True}


@app.get("/api/me")
def me(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    token = request.session.get("csrf_token")
    if not token:
        token = csrf_token()
        request.session["csrf_token"] = token
    biz_setting = db.get(AppSetting, "business_name")
    loc_name = None
    if user.location_id is not None:
        loc = db.get(Location, user.location_id)
        loc_name = loc.name if loc else None
    return {
        "user": {
            "id": user.id,
            "full_name": user.full_name,
            "username": user.username,
            "role": user.role,
            "location_id": user.location_id,
            "location_name": loc_name,
            "business_name": biz_setting.value if biz_setting else "STOW",
        },
        "csrf_token": token,
    }


@app.get("/api/locations")
def locations(user: User = Depends(current_user), db: Session = Depends(get_db)):
    q = select(Location).where(Location.active.is_(True)).order_by(Location.id)
    if user.role == "branch_manager":
        if user.location_id is None:
            raise HTTPException(403, "Your account is not assigned to a branch.")
        q = q.where(Location.id == user.location_id)

    main_loc_id = db.scalar(select(func.min(Location.id)))
    locs = db.scalars(q).all()

    # Pre-aggregate outgoing in-transit values by origin location
    outgoing_transit: dict[int, float] = defaultdict(float)
    dispatched_transfers = db.scalars(select(Transfer).where(Transfer.status == "dispatched")).all()
    if dispatched_transfers:
        tr_origin = {tr.id: tr.origin_id for tr in dispatched_transfers}
        for ln in db.scalars(select(TransferLine).where(TransferLine.transfer_id.in_(list(tr_origin.keys())))):
            outgoing_transit[tr_origin[ln.transfer_id]] += ln.qty_sent * (ln.dispatched_unit_cost or 0.0)

    out = []
    for x in locs:
        balances = db.scalars(select(StockBalance).where(StockBalance.location_id == x.id)).all()
        sku_count = sum(1 for b in balances if b.quantity > 0)
        avail_val = sum(b.quantity * b.average_cost for b in balances)
        in_transit_val = None if user.role == "branch_manager" else outgoing_transit.get(x.id, 0.0)
        out.append({
            "id": x.id,
            "name": x.name,
            "address": x.address,
            "manager_name": x.manager_name,
            "phone": x.phone,
            "is_main": x.id == main_loc_id,
            "sku_count": sku_count,
            "available_value_ghs": avail_val,
            "in_transit_value_ghs": in_transit_val,
        })
    return {"locations": out}


@app.post("/api/locations", dependencies=[Depends(verify_csrf)])
def add_location(payload: dict, user: User = Depends(require_roles("owner")), db: Session = Depends(get_db)):
    name = clean_str(payload.get("name"), "Location name", required=True, max_len=160)
    obj = Location(
        name=name,
        address=clean_str(payload.get("address"), "Address", max_len=255),
        manager_name=clean_str(payload.get("manager_name"), "Manager name", max_len=160),
        phone=clean_str(payload.get("phone"), "Phone", max_len=40),
    )
    db.add(obj)
    try:
        db.flush()
        record_event(db, user.id, "location_created", "location", obj.id, {"name": obj.name})
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "A location with that name already exists.")
    return {"id": obj.id, "name": obj.name}


@app.get("/api/items")
def items(q: str = "", user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role == "branch_manager" and user.location_id is None:
        raise HTTPException(403, "Your account is not assigned to a branch.")

    stmt = select(Item).where(Item.active.is_(True))
    if q:
        stmt = stmt.where((Item.name.ilike(f"%{q}%")) | (Item.sku.ilike(f"%{q}%")))
    item_list = db.scalars(stmt.order_by(Item.name)).all()
    if not item_list:
        return {"items": []}

    item_ids = [i.id for i in item_list]
    bal_stmt = select(StockBalance).where(StockBalance.item_id.in_(item_ids))
    if user.role == "branch_manager":
        bal_stmt = bal_stmt.where(StockBalance.location_id == user.location_id)
    bal_by_item: dict[int, list[StockBalance]] = defaultdict(list)
    for b in db.scalars(bal_stmt):
        bal_by_item[b.item_id].append(b)

    transit_by_item: dict[int, float] = defaultdict(float)
    if user.role != "branch_manager":
        dispatched_ids = db.scalars(select(Transfer.id).where(Transfer.status == "dispatched")).all()
        if dispatched_ids:
            for ln in db.scalars(
                select(TransferLine).where(
                    TransferLine.transfer_id.in_(dispatched_ids),
                    TransferLine.item_id.in_(item_ids),
                )
            ):
                transit_by_item[ln.item_id] += ln.qty_sent

    rows = []
    for i in item_list:
        balances = bal_by_item.get(i.id, [])
        total = sum(b.quantity for b in balances)
        total_value = sum(b.quantity * b.average_cost for b in balances)
        weighted_cost = (total_value / total) if total > 0 else i.unit_cost_ghs
        in_transit = None if user.role == "branch_manager" else transit_by_item.get(i.id, 0.0)
        low_stock = bool(i.reorder_point > 0 and total <= i.reorder_point)
        rows.append({
            "id": i.id,
            "sku": i.sku,
            "name": i.name,
            "unit": i.unit,
            "category": i.category,
            "unit_cost_ghs": weighted_cost,
            "master_unit_cost_ghs": i.unit_cost_ghs,
            "reorder_point": i.reorder_point,
            "batch_no": i.batch_no,
            "expiry_date": i.expiry_date,
            "total_available": total,
            "available": total,
            "total_in_transit": in_transit,
            "total_value_ghs": total_value,
            "low_stock": low_stock,
        })
    return {"items": rows}


@app.post("/api/items", dependencies=[Depends(verify_csrf)])
def create_item(payload: dict, user: User = Depends(require_roles("owner", "dispatcher")), db: Session = Depends(get_db)):
    raw_sku = clean_str(payload.get("sku"), "SKU", max_len=80)
    sku = raw_sku or f"STW-{uuid4().hex[:8].upper()}"
    name = clean_str(payload.get("name"), "Item name", required=True, max_len=180)
    unit = clean_str(payload.get("unit"), "Unit", max_len=40) or "unit"
    category = clean_str(payload.get("category"), "Category", max_len=100)
    batch_no = clean_str(payload.get("batch_no"), "Batch number", max_len=100)
    expiry_date = clean_str(payload.get("expiry_date"), "Expiry date", max_len=20)
    unit_cost = finite_number(payload.get("unit_cost_ghs", 0), "Unit cost", minimum=0)
    reorder_point = finite_number(payload.get("reorder_point", 0), "Reorder point", minimum=0)
    qty = finite_number(payload.get("initial_stock", 0), "Opening stock", minimum=0)

    loc = None
    if qty > 0:
        loc = db.scalar(select(Location).where(Location.active.is_(True)).order_by(Location.id).limit(1))
        if not loc:
            raise HTTPException(400, "Create an active location before adding opening stock.")

    item = Item(
        sku=sku,
        name=name,
        unit=unit,
        category=category,
        unit_cost_ghs=unit_cost,
        reorder_point=reorder_point,
        batch_no=batch_no,
        expiry_date=expiry_date,
    )
    db.add(item)
    try:
        db.flush()
        if qty > 0 and loc is not None:
            db.add(StockBalance(item_id=item.id, location_id=loc.id, quantity=qty, average_cost=item.unit_cost_ghs))
        record_event(db, user.id, "item_created", "item", item.id, {"sku": item.sku, "initial_stock": qty})
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "SKU already exists.")
    return {"id": item.id, "sku": item.sku}


@app.get("/api/items/export")
def export_items(user: User = Depends(require_roles("owner", "dispatcher")), db: Session = Depends(get_db)):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["sku", "name", "unit", "category", "unit_cost_ghs", "reorder_point", "batch_no", "expiry_date"])
    for i in db.scalars(select(Item).where(Item.active.is_(True)).order_by(Item.sku)):
        writer.writerow([
            csv_safe(i.sku),
            csv_safe(i.name),
            csv_safe(i.unit),
            csv_safe(i.category),
            i.unit_cost_ghs,
            i.reorder_point,
            csv_safe(i.batch_no),
            csv_safe(i.expiry_date),
        ])
    return StreamingResponse(
        iter([out.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=stow-items.csv"},
    )


@app.post("/api/items/import", dependencies=[Depends(verify_csrf)])
def import_items(
    payload: dict,
    user: User = Depends(require_roles("owner", "dispatcher")),
    db: Session = Depends(get_db),
):
    raw_csv = str(payload.get("csv") or "").lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(raw_csv))
    if not reader.fieldnames:
        raise HTTPException(400, "CSV must include sku and name columns.")
    reader.fieldnames = [h.strip() for h in reader.fieldnames if h is not None]
    if not {"sku", "name"}.issubset(set(reader.fieldnames)):
        raise HTTPException(400, "CSV must include sku and name columns.")

    main_loc = db.scalar(select(Location).where(Location.active.is_(True)).order_by(Location.id).limit(1))
    seen_skus: set[str] = set()
    created = 0
    for row in reader:
        sku = (row.get("sku") or "").strip()
        name = (row.get("name") or "").strip()
        if not sku or not name:
            continue
        if sku in seen_skus:
            continue
        if db.scalar(select(Item.id).where(Item.sku == sku)):
            seen_skus.add(sku)
            continue
        seen_skus.add(sku)
        unit_cost = finite_number(row.get("unit_cost_ghs") or 0, "Unit cost", minimum=0)
        reorder_pt = finite_number(row.get("reorder_point") or 0, "Reorder point", minimum=0)
        opening_qty = finite_number(row.get("available_qty") or 0, "Available quantity", minimum=0)
        new_item = Item(
            sku=sku,
            name=name,
            unit=(row.get("unit") or "").strip() or "unit",
            category=(row.get("category") or "").strip(),
            unit_cost_ghs=unit_cost,
            reorder_point=reorder_pt,
            batch_no=(row.get("batch_no") or "").strip(),
            expiry_date=(row.get("expiry_date") or "").strip(),
        )
        db.add(new_item)
        db.flush()
        if opening_qty > 0 and main_loc is not None:
            db.add(
                StockBalance(
                    item_id=new_item.id,
                    location_id=main_loc.id,
                    quantity=opening_qty,
                    average_cost=unit_cost,
                )
            )
        created += 1

    record_event(db, user.id, "items_imported", "item_batch", created)
    db.commit()
    return {"created": created}


@app.post("/api/items/{item_id}", dependencies=[Depends(verify_csrf)])
def update_item(
    item_id: int,
    payload: dict,
    user: User = Depends(require_roles("owner", "dispatcher")),
    db: Session = Depends(get_db),
):
    item = db.get(Item, item_id)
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
        item.expiry_date = clean_str(payload["expiry_date"], "Expiry date", max_len=20)
    if "reorder_point" in payload:
        item.reorder_point = finite_number(payload["reorder_point"], "Reorder point", minimum=0)
    # Unit cost is not overwritten here: weighted-average cost is maintained by stock receipts.
    record_event(db, user.id, "item_updated", "item", item.id)
    db.commit()
    return {"ok": True}


@app.post("/api/stock-in", dependencies=[Depends(verify_csrf)])
def stock_in(
    payload: dict,
    user: User = Depends(require_roles("owner", "dispatcher")),
    db: Session = Depends(get_db),
):
    item_id = positive_int(payload.get("item_id"), "Item ID")
    location_id = positive_int(payload.get("location_id"), "Location ID")
    qty = finite_number(payload.get("quantity", 0), "Quantity", minimum=0)
    if qty <= 0:
        raise HTTPException(400, "Quantity must be greater than zero.")
    note = clean_str(payload.get("note"), "Note", max_len=255)

    # Lock the item row first so concurrent receipts for the same SKU serialize,
    # including the first receipt where no balance row exists yet.
    item = db.scalar(select(Item).where(Item.id == item_id).with_for_update())
    loc = db.get(Location, location_id)
    if not item or not item.active or not loc or not loc.active:
        raise HTTPException(404, "Item or location not found.")

    raw_cost = payload.get("unit_cost_ghs")
    if raw_cost is None or (isinstance(raw_cost, str) and not raw_cost.strip()):
        incoming_cost = float(item.unit_cost_ghs)
    else:
        incoming_cost = finite_number(raw_cost, "Incoming unit cost", minimum=0)

    bal = db.scalar(
        select(StockBalance)
        .where(StockBalance.item_id == item.id, StockBalance.location_id == loc.id)
        .with_for_update()
    )
    if not bal:
        bal = StockBalance(item_id=item.id, location_id=loc.id, quantity=0, average_cost=0)
        db.add(bal)
        db.flush()

    old_qty = bal.quantity
    bal.average_cost = ((old_qty * bal.average_cost) + (qty * incoming_cost)) / (old_qty + qty) if (old_qty + qty) else incoming_cost
    bal.quantity = old_qty + qty
    record_event(
        db,
        user.id,
        "stock_received",
        "stock",
        f"{item.id}:{loc.id}",
        {"quantity": qty, "unit_cost_ghs": incoming_cost, "note": note},
    )
    db.commit()
    return {"ok": True, "quantity": bal.quantity, "average_cost": bal.average_cost}


@app.get("/api/overview")
def overview(user: User = Depends(current_user), db: Session = Depends(get_db)):
    if user.role == "branch_manager" and user.location_id is None:
        raise HTTPException(403, "Your account is not assigned to a branch.")
    loc_ids = (
        [user.location_id]
        if user.role == "branch_manager"
        else [x.id for x in db.scalars(select(Location).where(Location.active.is_(True)))]
    )
    balances = db.scalars(select(StockBalance).where(StockBalance.location_id.in_(loc_ids))).all() if loc_ids else []
    available_value = sum(x.quantity * x.average_cost for x in balances)

    transfer_stmt = select(Transfer).where(Transfer.status == "dispatched")
    transfer_stmt = branch_location_filter(transfer_stmt, user)
    active_transfers = db.scalars(transfer_stmt).all()
    pending = len(active_transfers)

    if user.role == "branch_manager":
        # Do not expose incoming blinded transfer monetary totals to branch managers
        transit_value = None
    else:
        transit_value = 0.0
        if active_transfers:
            tr_ids = [tr.id for tr in active_transfers]
            for ln in db.scalars(select(TransferLine).where(TransferLine.transfer_id.in_(tr_ids))):
                transit_value += ln.qty_sent * (ln.dispatched_unit_cost or 0.0)

    variance_stmt = select(Variance).where(Variance.status == "open")
    if user.role == "branch_manager":
        variance_stmt = variance_stmt.join(Transfer, Variance.transfer_id == Transfer.id).where(
            (Transfer.origin_id == user.location_id) | (Transfer.dest_id == user.location_id)
        )
    open_variances = db.scalar(select(func.count()).select_from(variance_stmt.subquery())) or 0
    return {
        "available_value_ghs": available_value,
        "in_transit_value_ghs": transit_value,
        "pending_transfers": pending,
        "open_variances": open_variances,
    }


def transfer_dict(db: Session, t: Transfer, viewer: User) -> dict:
    is_blinded = _is_blinded_for_viewer(t, viewer)
    raw_lines = db.scalars(
        select(TransferLine).where(TransferLine.transfer_id == t.id).order_by(TransferLine.item_id.asc())
    ).all()
    item_ids = [ln.item_id for ln in raw_lines]
    items_map = {it.id: it for it in db.scalars(select(Item).where(Item.id.in_(item_ids)))} if item_ids else {}

    lines = []
    total_value = 0.0
    for ln in raw_lines:
        item = items_map.get(ln.item_id)
        sku = item.sku if item else ""
        item_name = item.name if item else ""
        unit = item.unit if item else "unit"
        total_value += ln.qty_sent * (ln.dispatched_unit_cost or 0.0)
        variance_qty = (ln.qty_received - ln.qty_sent) if (not is_blinded and ln.qty_received is not None) else None
        lines.append({
            "id": ln.id,
            "item_id": ln.item_id,
            "sku": sku,
            "item_name": item_name,
            "name": item_name,
            "unit": unit,
            "qty": None if is_blinded else ln.qty_sent,
            "qty_sent": None if is_blinded else ln.qty_sent,
            "sent_qty": None if is_blinded else ln.qty_sent,
            "dispatched_unit_cost": None if is_blinded else ln.dispatched_unit_cost,
            "qty_received": ln.qty_received,
            "counted_qty": ln.qty_received,
            "variance_qty": variance_qty,
        })

    variance = db.scalar(select(Variance).where(Variance.transfer_id == t.id))
    origin = db.get(Location, t.origin_id)
    dest = db.get(Location, t.dest_id)
    creator = db.get(User, t.created_by)
    receiver = db.get(User, t.received_by) if t.received_by else None
    resolver = db.get(User, variance.resolved_by) if (variance and variance.resolved_by) else None
    created_iso = t.created_at.isoformat() if t.created_at else ""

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
        "created_at": created_iso,
        "dispatched_at": created_iso,
        "received_at": t.received_at.isoformat() if t.received_at else None,
        "created_by_name": creator.full_name if creator else "",
        "dispatched_by_name": creator.full_name if creator else "",
        "received_by_name": receiver.full_name if receiver else "",
        "total_value_ghs": None if is_blinded else total_value,
        "total_loss_ghs": 0.0 if is_blinded else _compute_transfer_loss(raw_lines),
        "lines": lines,
        "items": lines,
        "variance_id": variance.id if variance else None,
        "variance_summary": variance.summary if variance else "",
        "overridden_by_name": resolver.full_name if resolver else "",
        "override_reason": variance.resolution_reason if variance else "",
    }


@app.get("/api/transfers")
def transfers(user: User = Depends(current_user), db: Session = Depends(get_db)):
    q = select(Transfer).order_by(Transfer.created_at.desc())
    q = branch_location_filter(q, user)
    return {"transfers": [transfer_dict(db, t, user) for t in db.scalars(q)]}


@app.post("/api/transfers", dependencies=[Depends(verify_csrf)])
def create_transfer(
    payload: dict,
    user: User = Depends(require_roles("owner", "dispatcher")),
    db: Session = Depends(get_db),
):
    origin_id = positive_int(payload.get("origin_id"), "Origin location")
    dest_id = positive_int(payload.get("dest_id"), "Destination location")
    origin = db.get(Location, origin_id)
    dest = db.get(Location, dest_id)
    if not origin or not origin.active or not dest or not dest.active or origin.id == dest.id:
        raise HTTPException(400, "Select two different valid active locations.")

    lines = payload.get("lines")
    if not isinstance(lines, list) or not lines:
        raise HTTPException(400, "At least one transfer line is required.")

    normalized_lines: list[tuple[int, float]] = []
    seen_items: set[int] = set()
    for line in lines:
        if not isinstance(line, dict):
            raise HTTPException(400, "Each transfer line must be an object with item_id and qty.")
        item_id = positive_int(line.get("item_id"), "Item ID")
        qty = finite_number(line.get("qty", 0), "Transfer quantity", minimum=0)
        if qty <= 0:
            raise HTTPException(400, "Each transfer line needs a valid item and positive quantity.")
        if item_id in seen_items:
            raise HTTPException(400, "An item may appear only once on a transfer.")
        seen_items.add(item_id)
        normalized_lines.append((item_id, qty))

    # Lock item rows in deterministic order to serialize competing transfers and stock-ins.
    locked_items: dict[int, Item] = {}
    for item_id, _ in sorted(normalized_lines):
        item = db.scalar(select(Item).where(Item.id == item_id).with_for_update())
        if not item or not item.active:
            raise HTTPException(400, "Each transfer line needs a valid active item and positive quantity.")
        locked_items[item_id] = item

    # Lock balances and verify sufficiency before mutating any state.
    locked_balances: dict[int, StockBalance] = {}
    for item_id, qty in sorted(normalized_lines):
        item = locked_items[item_id]
        bal = db.scalar(
            select(StockBalance)
            .where(StockBalance.item_id == item.id, StockBalance.location_id == origin.id)
            .with_for_update()
        )
        if not bal or bal.quantity < qty:
            raise HTTPException(409, f"Insufficient available stock for {item.name}.")
        locked_balances[item_id] = bal

    transfer = Transfer(
        waybill_no=f"STW-{utcnow():%Y%m%d}-{uuid4().hex[:6].upper()}",
        origin_id=origin.id,
        dest_id=dest.id,
        driver_name=clean_str(payload.get("driver_name"), "Driver name", max_len=160),
        vehicle_plate=clean_str(payload.get("vehicle_plate"), "Vehicle plate", max_len=50),
        handoff_code=secrets.token_urlsafe(8),
        created_by=user.id,
    )
    db.add(transfer)
    db.flush()

    for item_id, qty in normalized_lines:
        bal = locked_balances[item_id]
        dispatch_cost = bal.average_cost
        bal.quantity -= qty
        db.add(
            TransferLine(
                transfer_id=transfer.id,
                item_id=item_id,
                qty_sent=qty,
                dispatched_unit_cost=dispatch_cost,
            )
        )

    record_event(
        db,
        user.id,
        "transfer_dispatched",
        "transfer",
        transfer.id,
        {"waybill_no": transfer.waybill_no, "origin_id": origin.id, "dest_id": dest.id},
    )
    db.commit()
    return {"id": transfer.id, "waybill_no": transfer.waybill_no}


@app.get("/api/transfers/{transfer_id}")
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


@app.post("/api/transfers/{transfer_id}/receive", dependencies=[Depends(verify_csrf)])
def receive_transfer(
    transfer_id: int,
    payload: dict,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    t = db.scalar(select(Transfer).where(Transfer.id == transfer_id).with_for_update())
    if not t or t.status != "dispatched":
        raise HTTPException(409, "Transfer is not awaiting receipt.")
    if user.role == "branch_manager" and user.location_id != t.dest_id:
        raise HTTPException(403, "Only the destination branch can receive this transfer.")
    if user.role not in {"owner", "dispatcher", "branch_manager"}:
        raise HTTPException(403, "You do not have permission to receive transfers.")

    supplied_code = clean_str(payload.get("handoff_code"), "Handoff code", max_len=100)
    if not supplied_code or not hmac.compare_digest(supplied_code, t.handoff_code):
        raise HTTPException(403, "Invalid handoff code.")

    counts = payload.get("counts")
    if not isinstance(counts, dict):
        raise HTTPException(400, "Enter a physical count for every transfer line.")

    # Order lines deterministically by item_id to prevent PostgreSQL deadlocks.
    transfer_lines = db.scalars(
        select(TransferLine).where(TransferLine.transfer_id == t.id).order_by(TransferLine.item_id.asc())
    ).all()

    # Validate all counts BEFORE mutating any rows.
    parsed_counts: dict[int, float] = {}
    for ln in transfer_lines:
        key = str(ln.item_id)
        if key not in counts:
            raise HTTPException(400, "Enter a physical count for every transfer line.")
        parsed_counts[ln.item_id] = finite_number(counts[key], "Received count", minimum=0)

    discrepancies = []
    for ln in transfer_lines:
        count = parsed_counts[ln.item_id]
        ln.qty_received = count
        if count != ln.qty_sent:
            discrepancies.append({
                "item_id": ln.item_id,
                "sent": ln.qty_sent,
                "received": count,
                "dispatched_unit_cost": ln.dispatched_unit_cost,
            })
        else:
            # Lock the item row in deterministic item_id order to serialize destination receipts.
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
            cost = ln.dispatched_unit_cost
            prior_qty = bal.quantity
            bal.average_cost = ((prior_qty * bal.average_cost) + (count * cost)) / (prior_qty + count) if (prior_qty + count) else cost
            bal.quantity = prior_qty + count

    t.status = "disputed" if discrepancies else "verified"
    t.received_at = utcnow()
    t.received_by = user.id
    if discrepancies:
        db.add(Variance(transfer_id=t.id, summary=json.dumps(discrepancies)))
    record_event(db, user.id, "transfer_received", "transfer", t.id, {"status": t.status, "discrepancies": discrepancies})
    db.commit()
    return {"ok": True, "status": t.status, "variance": bool(discrepancies)}


@app.get("/api/variances")
def variances(user: User = Depends(current_user), db: Session = Depends(get_db)):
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
            "resolved_by_name": resolvers_map.get(v.resolved_by, "") if v.resolved_by else "",
            "resolution_reason": v.resolution_reason,
            "waybill_no": tr.waybill_no if tr else "",
            "origin_name": locs_map.get(tr.origin_id, "") if tr else "",
            "dest_name": locs_map.get(tr.dest_id, "") if tr else "",
            "total_loss_ghs": loss_ghs,
            "override_reason": v.resolution_reason,
        })
    return {"variances": out}


@app.post("/api/variances/{variance_id}/resolve", dependencies=[Depends(verify_csrf)])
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
    # Deliberately records owner authorization only. Stock adjustment policy is not inferred.
    v.status = "resolved"
    v.resolved_by = user.id
    v.resolved_at = utcnow()
    v.resolution_reason = reason
    t = db.scalar(select(Transfer).where(Transfer.id == v.transfer_id).with_for_update())
    if t:
        t.status = "overridden"
    record_event(db, user.id, "variance_authorized", "variance", v.id, {"reason": reason})
    db.commit()
    return {"ok": True}


@app.get("/api/users")
def users(user: User = Depends(require_roles("owner")), db: Session = Depends(get_db)):
    all_users = db.scalars(select(User).order_by(User.id)).all()
    loc_ids = {u.location_id for u in all_users if u.location_id is not None}
    loc_map = {loc.id: loc.name for loc in db.scalars(select(Location).where(Location.id.in_(loc_ids)))} if loc_ids else {}
    return {
        "users": [
            {
                "id": u.id,
                "full_name": u.full_name,
                "username": u.username,
                "role": u.role,
                "location_id": u.location_id,
                "location_name": loc_map.get(u.location_id) if u.location_id is not None else None,
                "active": u.active,
                "email": u.email,
                "phone": u.phone,
            }
            for u in all_users
        ]
    }


@app.post("/api/users", dependencies=[Depends(verify_csrf)])
def add_user(payload: dict, user: User = Depends(require_roles("owner")), db: Session = Depends(get_db)):
    role = clean_str(payload.get("role"), "Role", required=True, max_len=30)
    if role not in {"owner", "dispatcher", "branch_manager"}:
        raise HTTPException(400, "Invalid role.")
    pin = str(payload.get("pin") or "")
    if len(pin) < 8:
        raise HTTPException(400, "Use a password of at least 8 characters.")
    full_name = clean_str(payload.get("full_name"), "Full name", required=True, max_len=160)
    username = clean_str(payload.get("username"), "Username", required=True, max_len=80).lower()
    email = clean_str(payload.get("email"), "Email", max_len=200).lower() or None
    phone = clean_str(payload.get("phone"), "Phone", max_len=40) or None

    raw_loc = payload.get("location_id")
    location_id: int | None = None
    if raw_loc is not None and str(raw_loc).strip() != "":
        location_id = positive_int(raw_loc, "Location ID")

    if role == "branch_manager":
        if location_id is None:
            raise HTTPException(400, "A valid branch location is required for a branch manager.")
        loc = db.get(Location, location_id)
        if not loc or not loc.active:
            raise HTTPException(400, "A valid branch location is required for a branch manager.")
    elif location_id is not None:
        loc = db.get(Location, location_id)
        if not loc or not loc.active:
            raise HTTPException(400, "Selected location does not exist.")

    if email:
        existing_email = db.scalar(select(User.id).where(func.lower(User.email) == email))
        if existing_email:
            raise HTTPException(409, "Email address is already in use.")

    u = User(
        full_name=full_name,
        username=username,
        email=email,
        phone=phone,
        role=role,
        location_id=location_id,
        password_hash=hash_password(pin),
    )
    db.add(u)
    try:
        db.flush()
        record_event(db, user.id, "user_created", "user", u.id, {"username": u.username, "role": u.role})
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "Username already exists.")
    return {"id": u.id}


@app.post("/api/users/{user_id}/status", dependencies=[Depends(verify_csrf)])
def set_user_status(
    user_id: int,
    payload: dict,
    user: User = Depends(require_roles("owner")),
    db: Session = Depends(get_db),
):
    target = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if not target:
        raise HTTPException(404, "User not found.")
    if target.id == user.id:
        raise HTTPException(400, "You cannot deactivate your own account.")
    next_active = parse_bool(payload.get("active", False), "Active status")
    if target.role == "owner" and not next_active:
        active_owners = db.scalar(
            select(func.count(User.id)).where(User.role == "owner", User.active.is_(True), User.id != target.id)
        ) or 0
        if active_owners < 1:
            raise HTTPException(400, "At least one active owner account must remain.")
    target.active = next_active
    record_event(db, user.id, "user_status_changed", "user", target.id, {"active": target.active})
    db.commit()
    return {"ok": True}


@app.get("/api/audit")
def audit(user: User = Depends(require_roles("owner")), db: Session = Depends(get_db)):
    rows = db.scalars(select(AuditEvent).order_by(AuditEvent.id.desc()).limit(500)).all()
    actor_ids = {x.actor_id for x in rows if x.actor_id is not None}
    actor_map = {u.id: u.full_name for u in db.scalars(select(User).where(User.id.in_(actor_ids)))} if actor_ids else {}
    return {
        "logs": [
            {
                "id": x.id,
                "action": x.action,
                "entity_type": x.entity_type,
                "entity_id": x.entity_id,
                "details": x.details,
                "created_at": x.created_at.isoformat(),
                "actor_name": actor_map.get(x.actor_id, "System") if x.actor_id else "System",
            }
            for x in rows
        ]
    }


@app.get("/api/audit/verify")
def audit_verify(user: User = Depends(require_roles("owner")), db: Session = Depends(get_db)):
    rows = db.scalars(select(AuditEvent).order_by(AuditEvent.id)).all()
    previous = "0" * 64
    for row in rows:
        try:
            payload = json.loads(row.details)
            if (
                payload.get("actor") != row.actor_id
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


# Serve the public and workspace frontend pages from the same FastAPI application.
# API routes remain under /api; static assets remain under /static.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = PROJECT_ROOT / "static"

if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/sw.js", include_in_schema=False)
def serve_service_worker():
    sw_path = STATIC_DIR / "sw.js"
    if not sw_path.is_file():
        raise HTTPException(404, "Service worker not found.")
    return FileResponse(
        str(sw_path),
        media_type="application/javascript",
        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"},
    )


def _serve_html_or_404(filename: str):
    target = PROJECT_ROOT / filename
    if not target.is_file():
        raise HTTPException(404, "Frontend page is served separately.")
    return FileResponse(str(target))


@app.get("/", include_in_schema=False)
@app.get("/welcome", include_in_schema=False)
def serve_welcome():
    target = PROJECT_ROOT / "index.html"
    if not target.is_file():
        return {"service": "stow-api", "status": "ok", "health": "/health"}
    return FileResponse(str(target))


@app.get("/setup", include_in_schema=False)
def serve_setup():
    return _serve_html_or_404("setup.html")


@app.get("/login", include_in_schema=False)
def serve_login():
    return _serve_html_or_404("login.html")


@app.get("/app", include_in_schema=False)
@app.get("/receive", include_in_schema=False)
def serve_app():
    return _serve_html_or_404("app.html")


@app.get("/waybill/{transfer_id}/print", include_in_schema=False)
def serve_waybill_print(transfer_id: int):
    return _serve_html_or_404("waybill.html")


@app.get("/privacy", include_in_schema=False)
def serve_privacy():
    return _serve_html_or_404("privacy.html")


@app.get("/terms", include_in_schema=False)
def serve_terms():
    return _serve_html_or_404("terms.html")
