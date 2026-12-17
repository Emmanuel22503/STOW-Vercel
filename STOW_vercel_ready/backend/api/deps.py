from urllib.parse import urlparse
import hmac
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session
from backend.core.database import get_db
from backend.models.entities import User


def _extract_origin(header_val: str | None) -> str:
    if not header_val:
        return ""
    parsed = urlparse(header_val)
    if not parsed.scheme or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}".rstrip("/")


def _is_trusted_origin(request: Request, origin_header: str) -> bool:
    normalized = origin_header.rstrip("/")
    allowed = set(getattr(request.app.state, "allowed_origins", []) or [])
    base_origin = _extract_origin(str(request.base_url))
    if base_origin:
        allowed.add(base_origin)
    forwarded_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip()
    forwarded_host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").split(",")[0].strip()
    if forwarded_proto and forwarded_host:
        allowed.add(f"{forwarded_proto}://{forwarded_host}".rstrip("/"))
    elif forwarded_host:
        scheme = request.url.scheme or "http"
        allowed.add(f"{scheme}://{forwarded_host}".rstrip("/"))
    return normalized in allowed


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    raw = request.cookies.get("stow_session")
    if not raw:
        raise HTTPException(401, "Authentication required.")
    user_id = request.session.get("user_id") if hasattr(request, "session") else None
    if not user_id:
        raise HTTPException(401, "Session expired. Please sign in again.")
    user = db.get(User, int(user_id))
    if not user or not user.active:
        raise HTTPException(401, "Account is inactive or unavailable.")
    return user


def require_roles(*roles):
    def dependency(user: User = Depends(current_user)):
        if user.role not in roles:
            raise HTTPException(403, "You do not have permission to perform this action.")
        return user
    return dependency


def verify_csrf(request: Request):
    if request.method in {"GET", "HEAD", "OPTIONS"}:
        return
    # First-run setup and login can occur without a pre-existing CSRF token (or while replacing a stale session).
    # Always verify trusted Origin/Referer when present so cross-site login/setup CSRF is blocked.
    if request.url.path in {"/api/setup", "/api/login"}:
        origin = request.headers.get("origin")
        if origin and not _is_trusted_origin(request, origin):
            raise HTTPException(403, "Untrusted request origin.")
        referer = request.headers.get("referer")
        if not origin and referer:
            ref_origin = _extract_origin(referer)
            if ref_origin and not _is_trusted_origin(request, ref_origin):
                raise HTTPException(403, "Untrusted request origin.")
        return
    expected = request.session.get("csrf_token", "") if hasattr(request, "session") else ""
    supplied = request.headers.get("X-CSRF-Token", "")
    if not supplied or not expected or not hmac.compare_digest(supplied, expected):
        raise HTTPException(403, "Invalid or missing CSRF token.")
