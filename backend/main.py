from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool
from starlette.middleware.sessions import SessionMiddleware

from backend.api.routers.auth import reset_login_rate_limits, router as auth_router
from backend.api.routers.inventory import router as inventory_router
from backend.api.routers.transfers import router as transfers_router
from backend.core.config import settings
from backend.core.database import Base, engine, get_db
from backend.services.inventory import finite_number  # noqa: F401 - re-exported for test compatibility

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
    version="2.0.0",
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
    allow_headers=["Content-Type", "X-CSRF-Token", "Idempotency-Key"],
)


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response: Response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; script-src 'self'; style-src 'self' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none';",
    )
    if settings.app_env == "production":
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.get("/health")
def health(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(503, "Database connection failed.") from exc
    return {"status": "ok", "service": "stow-api", "database": "ok"}


# Mount modular domain routers
app.include_router(auth_router)
app.include_router(inventory_router)
app.include_router(transfers_router)

# Serve public & workspace frontend pages locally (on Vercel, CDN serves public/ directly)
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


@app.get("/install", include_in_schema=False)
def serve_install():
    return _serve_html_or_404("install.html")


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


__all__ = ["app", "finite_number", "reset_login_rate_limits", "run_pending_migrations"]
