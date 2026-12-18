from datetime import timedelta
from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from backend.api.deps import current_user, require_roles, verify_csrf
from backend.core.audit import record_event
from backend.core.database import get_db
from backend.core.security import csrf_token, hash_password, verify_password
from backend.models.entities import AppSetting, Location, LoginAttempt, User, utcnow
from backend.services.inventory import clean_str, parse_bool, positive_int

router = APIRouter(tags=["auth"])

_LOGIN_WINDOW_SECONDS = 300
_LOGIN_MAX_FAILURES = 10


def _client_key(request: Request, identifier: str) -> str:
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    ip = forwarded or (request.client.host if request.client else "unknown")
    return f"{ip}:{identifier.lower()}"[:200]


def _check_login_rate_limit(db: Session, key: str) -> None:
    cutoff = utcnow() - timedelta(seconds=_LOGIN_WINDOW_SECONDS)
    db.execute(delete(LoginAttempt).where(LoginAttempt.attempted_at < cutoff))
    recent = db.scalar(
        select(func.count())
        .select_from(LoginAttempt)
        .where(LoginAttempt.key == key, LoginAttempt.attempted_at >= cutoff)
    ) or 0
    if recent >= _LOGIN_MAX_FAILURES:
        raise HTTPException(429, "Too many failed sign-in attempts. Please wait a few minutes and try again.")


def _record_login_failure(db: Session, key: str) -> None:
    db.add(LoginAttempt(key=key, attempted_at=utcnow()))
    db.commit()


def _clear_login_failures(db: Session, key: str) -> None:
    db.execute(delete(LoginAttempt).where(LoginAttempt.key == key))


def _clear_user_lockouts(db: Session, user: User) -> None:
    """Clear any rate-limit rows for a user's username or email across client IPs."""
    suffixes = []
    if user.username:
        suffixes.append(f":{user.username.lower()}")
    if user.email:
        suffixes.append(f":{user.email.lower()}")
    if not suffixes:
        return
    rows = db.scalars(select(LoginAttempt)).all()
    ids_to_delete = [r.id for r in rows if any(r.key.lower().endswith(s) for s in suffixes)]
    if ids_to_delete:
        db.execute(delete(LoginAttempt).where(LoginAttempt.id.in_(ids_to_delete)))


def reset_login_rate_limits(db: Session | None = None) -> None:
    """Clear stored login rate-limit rows (helper for automated tests)."""
    if db is not None:
        db.execute(delete(LoginAttempt))
        db.commit()


def _serialize_user(user: User, loc_map: dict[int, str] | None = None) -> dict:
    loc_name = None
    if user.location_id is not None and loc_map is not None:
        loc_name = loc_map.get(user.location_id)
    return {
        "id": user.id,
        "full_name": user.full_name,
        "username": user.username,
        "email": user.email,
        "phone": user.phone,
        "role": user.role,
        "location_id": user.location_id,
        "location_name": loc_name,
        "active": user.active,
    }


def _main_location_id(db: Session) -> int | None:
    setting = db.get(AppSetting, "main_location_id")
    if setting and setting.value.isdigit():
        return int(setting.value)
    first = db.scalar(select(Location).order_by(Location.id))
    return first.id if first else None


@router.get("/api/setup/status")
def setup_status(db: Session = Depends(get_db)):
    has_owner = db.scalar(select(func.count()).select_from(User)) > 0
    return {"setup_required": not has_owner}


@router.post("/api/setup", dependencies=[Depends(verify_csrf)])
def setup_workspace(payload: dict, request: Request, db: Session = Depends(get_db)):
    if db.scalar(select(func.count()).select_from(User)) > 0:
        raise HTTPException(409, "Workspace is already configured.")
    pin = str(payload.get("owner_pin") or "")
    if len(pin) < 8:
        raise HTTPException(400, "Use a password of at least 8 characters.")
    if "owner_pin_confirm" in payload:
        confirm = str(payload.get("owner_pin_confirm") or "")
        if confirm != pin:
            raise HTTPException(400, "Passwords do not match.")
    business_name = clean_str(payload.get("business_name"), "Business name", required=True, max_len=160)
    main_store_name = clean_str(payload.get("main_store_name"), "Main store name", required=True, max_len=160)
    main_store_address = clean_str(payload.get("main_store_address"), "Main store address", max_len=255)
    owner_name = clean_str(payload.get("owner_name"), "Owner name", required=True, max_len=160)
    owner_username = clean_str(payload.get("owner_username"), "Owner username", required=True, max_len=80).lower()
    if any(ch.isspace() for ch in owner_username):
        raise HTTPException(400, "Owner username cannot contain spaces.")
    owner_email = clean_str(payload.get("owner_email"), "Owner email", max_len=200).lower() or None
    owner_phone = clean_str(payload.get("owner_phone"), "Owner phone", max_len=40) or None

    main_store = Location(
        name=main_store_name,
        address=main_store_address,
        manager_name=owner_name,
        phone=owner_phone or "",
    )
    db.add(main_store)
    db.flush()
    owner = User(
        full_name=owner_name,
        username=owner_username,
        email=owner_email,
        phone=owner_phone,
        password_hash=hash_password(pin),
        role="owner",
        location_id=main_store.id,
        active=True,
    )
    db.add(owner)
    db.add(AppSetting(key="business_name", value=business_name))
    db.add(AppSetting(key="main_location_id", value=str(main_store.id)))
    db.commit()

    # Auto-sign in the new owner immediately so first-run setup lands straight in the workspace.
    request.session.clear()
    request.session["user_id"] = owner.id
    request.session["csrf_token"] = csrf_token()
    return {
        "ok": True,
        "user": _serialize_user(owner, {main_store.id: main_store.name}),
        "business_name": business_name,
        "csrf_token": request.session["csrf_token"],
    }


@router.post("/api/login", dependencies=[Depends(verify_csrf)])
def login(payload: dict, request: Request, db: Session = Depends(get_db)):
    identifier = clean_str(payload.get("identifier"), "Username or email", required=True, max_len=200).lower()
    password = str(payload.get("password") or "")
    if not password:
        raise HTTPException(400, "Password is required.")

    rate_key = _client_key(request, identifier)
    _check_login_rate_limit(db, rate_key)

    user = db.scalar(
        select(User).where(
            (func.lower(User.username) == identifier) | (func.lower(User.email) == identifier)
        )
    )
    if not user or not user.active or not verify_password(password, user.password_hash):
        _record_login_failure(db, rate_key)
        raise HTTPException(401, "Invalid credentials.")

    _clear_login_failures(db, rate_key)
    request.session.clear()
    request.session["user_id"] = user.id
    request.session["csrf_token"] = csrf_token()
    record_event(db, user.id, "login", "user", user.id)
    db.commit()
    loc_map = {}
    if user.location_id is not None:
        loc = db.get(Location, user.location_id)
        if loc:
            loc_map[loc.id] = loc.name
    return {"user": _serialize_user(user, loc_map), "csrf_token": request.session["csrf_token"]}


@router.post("/api/logout", dependencies=[Depends(verify_csrf)])
def logout(request: Request):
    request.session.clear()
    return {"ok": True}


@router.get("/api/me")
def me(request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)):
    setting = db.get(AppSetting, "business_name")
    loc_map = {}
    if user.location_id is not None:
        loc = db.get(Location, user.location_id)
        if loc:
            loc_map[loc.id] = loc.name
    return {
        "user": _serialize_user(user, loc_map),
        "business_name": setting.value if setting else "STOW",
        "main_location_id": _main_location_id(db),
        "csrf_token": request.session.get("csrf_token"),
    }


@router.get("/api/users")
def users(user: User = Depends(require_roles("owner")), db: Session = Depends(get_db)):
    all_users = db.scalars(select(User).order_by(User.id)).all()
    loc_ids = {u.location_id for u in all_users if u.location_id is not None}
    loc_map = {loc.id: loc.name for loc in db.scalars(select(Location).where(Location.id.in_(loc_ids)))} if loc_ids else {}
    return {"users": [_serialize_user(u, loc_map) for u in all_users]}


@router.post("/api/users", dependencies=[Depends(verify_csrf)])
def add_user(payload: dict, user: User = Depends(require_roles("owner")), db: Session = Depends(get_db)):
    role = clean_str(payload.get("role"), "Role", required=True, max_len=30)
    if role not in {"owner", "dispatcher", "branch_manager"}:
        raise HTTPException(400, "Invalid role.")
    pin = str(payload.get("pin") or "")
    if len(pin) < 8:
        raise HTTPException(400, "Use a password of at least 8 characters.")
    full_name = clean_str(payload.get("full_name"), "Full name", required=True, max_len=160)
    username = clean_str(payload.get("username"), "Username", required=True, max_len=80).lower()
    if any(ch.isspace() for ch in username):
        raise HTTPException(400, "Username cannot contain spaces.")
    email = clean_str(payload.get("email"), "Email", max_len=200).lower() or None
    phone = clean_str(payload.get("phone"), "Phone", max_len=40) or None

    raw_loc = payload.get("location_id")
    loc_id = None
    if raw_loc is not None and str(raw_loc).strip() != "":
        loc_id = positive_int(raw_loc, "Location")
    if role == "branch_manager" and loc_id is None:
        raise HTTPException(400, "Branch manager must be assigned to a branch.")
    if loc_id is not None:
        loc = db.get(Location, loc_id)
        if not loc or not loc.active:
            raise HTTPException(404, "Selected location not found.")

    if db.scalar(select(User).where(func.lower(User.username) == username)):
        raise HTTPException(409, "Username already exists.")
    if email and db.scalar(select(User).where(func.lower(User.email) == email)):
        raise HTTPException(409, "Email address is already in use.")

    created = User(
        full_name=full_name,
        username=username,
        email=email,
        phone=phone,
        password_hash=hash_password(pin),
        role=role,
        location_id=loc_id,
        active=True,
    )
    db.add(created)
    db.flush()
    record_event(db, user.id, "user_created", "user", created.id, {"role": role, "location_id": loc_id})
    db.commit()
    return {"id": created.id}


@router.post("/api/auth/change-password", dependencies=[Depends(verify_csrf)])
def change_own_password(
    payload: dict,
    request: Request,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    current_password = str(payload.get("current_password") or "")
    new_password = str(payload.get("new_password") or "")
    if not current_password:
        raise HTTPException(400, "Current password is required.")
    if len(new_password) < 8:
        raise HTTPException(400, "New password must be at least 8 characters.")
    if "confirm_password" in payload and str(payload.get("confirm_password") or "") != new_password:
        raise HTTPException(400, "New passwords do not match.")
    target = db.scalar(select(User).where(User.id == user.id).with_for_update())
    if not target or not verify_password(current_password, target.password_hash):
        raise HTTPException(400, "Current password is incorrect.")
    if new_password == current_password:
        raise HTTPException(400, "Choose a new password different from your current password.")
    target.password_hash = hash_password(new_password)
    _clear_user_lockouts(db, target)
    new_csrf = csrf_token()
    request.session["csrf_token"] = new_csrf
    record_event(db, target.id, "password_changed", "user", target.id)
    db.commit()
    return {"ok": True, "csrf_token": new_csrf}


@router.post("/api/users/{user_id}/reset-password", dependencies=[Depends(verify_csrf)])
def reset_user_password(
    user_id: int,
    payload: dict,
    user: User = Depends(require_roles("owner")),
    db: Session = Depends(get_db),
):
    new_password = str(payload.get("new_password") or "")
    if len(new_password) < 8:
        raise HTTPException(400, "New password must be at least 8 characters.")
    if "confirm_password" in payload and str(payload.get("confirm_password") or "") != new_password:
        raise HTTPException(400, "Passwords do not match.")
    target = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if not target:
        raise HTTPException(404, "User not found.")
    target.password_hash = hash_password(new_password)
    _clear_user_lockouts(db, target)
    record_event(db, user.id, "password_reset", "user", target.id, {"target_username": target.username})
    db.commit()
    return {"ok": True}


@router.post("/api/users/{user_id}/status", dependencies=[Depends(verify_csrf)])
def set_user_status(user_id: int, payload: dict, user: User = Depends(require_roles("owner")), db: Session = Depends(get_db)):
    target = db.scalar(select(User).where(User.id == user_id).with_for_update())
    if not target:
        raise HTTPException(404, "User not found.")
    if "active" not in payload:
        raise HTTPException(400, "Active status is required.")
    desired = parse_bool(payload.get("active"), "Active status")
    if target.id == user.id and not desired:
        raise HTTPException(400, "You cannot deactivate your own active owner account.")
    if target.role == "owner" and not desired:
        active_owners = db.scalar(
            select(func.count()).select_from(User).where(User.role == "owner", User.active.is_(True), User.id != target.id)
        )
        if not active_owners:
            raise HTTPException(400, "At least one active owner account is required.")
    target.active = desired
    record_event(db, user.id, "user_status_changed", "user", target.id, {"active": target.active})
    db.commit()
    return {"ok": True}
