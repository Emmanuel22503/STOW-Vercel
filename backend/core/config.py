import os
from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def normalize_database_url(url: str) -> str:
    """Normalize PostgreSQL URLs to use psycopg v3 driver installed in requirements.txt."""
    cleaned = (url or "").strip()
    if cleaned.startswith("postgres://"):
        return "postgresql+psycopg://" + cleaned[len("postgres://"):]
    if cleaned.startswith("postgresql://"):
        return "postgresql+psycopg://" + cleaned[len("postgresql://"):]
    return cleaned


_DEFAULT_DEV_CORS = "http://localhost:8099,http://127.0.0.1:8099"


class Settings(BaseSettings):
    app_env: str = "development"
    app_secret_key: str = "development-only-change-this-secret"
    database_url: str = ""
    postgres_url: str = ""
    database_url_unpooled: str = ""
    postgres_url_non_pooling: str = ""
    session_cookie_secure: bool = False
    session_cookie_samesite: str = "lax"
    session_ttl_hours: int = 12
    cors_origins: str = _DEFAULT_DEV_CORS
    auto_migrate: bool | None = None
    vercel: str = ""
    vercel_env: str = ""
    vercel_url: str = ""
    vercel_project_production_url: str = ""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @model_validator(mode="after")
    def _apply_vercel_and_db_defaults(self):
        is_vercel = self.vercel == "1"
        if is_vercel:
            if not os.environ.get("APP_ENV") and self.vercel_env == "production":
                self.app_env = "production"
            if not os.environ.get("SESSION_COOKIE_SECURE"):
                self.session_cookie_secure = True
            if self.auto_migrate is None:
                self.auto_migrate = True
        if self.auto_migrate is None:
            self.auto_migrate = False
        if not self.database_url:
            self.database_url = self.postgres_url or "sqlite:///./stow_dev.db"
        return self

    @property
    def is_vercel(self) -> bool:
        return self.vercel == "1"

    @property
    def allowed_origins(self) -> list[str]:
        raw = [v.strip().rstrip("/") for v in self.cors_origins.split(",") if v.strip()]
        vercel_origins: list[str] = []
        for host in (self.vercel_project_production_url, self.vercel_url):
            h = (host or "").strip().removeprefix("https://").removeprefix("http://").rstrip("/")
            if h:
                origin = f"https://{h}"
                if origin not in vercel_origins:
                    vercel_origins.append(origin)
        if vercel_origins:
            # If user left default localhost CORS_ORIGINS on Vercel production, replace with Vercel HTTPS origins.
            if self.cors_origins.strip() == _DEFAULT_DEV_CORS and self.app_env == "production":
                return vercel_origins
            merged = list(raw)
            for vo in vercel_origins:
                if vo not in merged:
                    merged.append(vo)
            return merged
        return raw

    @property
    def sqlalchemy_database_url(self) -> str:
        return normalize_database_url(self.database_url)

    @property
    def migrations_database_url(self) -> str:
        direct = self.database_url_unpooled or self.postgres_url_non_pooling
        return normalize_database_url(direct or self.database_url)


def validate_settings(cfg: Settings) -> None:
    if cfg.session_ttl_hours <= 0:
        raise RuntimeError("SESSION_TTL_HOURS must be a positive integer")
    samesite = (cfg.session_cookie_samesite or "").strip().lower()
    if samesite not in {"lax", "strict", "none"}:
        raise RuntimeError("SESSION_COOKIE_SAMESITE must be one of: lax, strict, none")
    if samesite == "none" and not cfg.session_cookie_secure:
        raise RuntimeError("SESSION_COOKIE_SECURE must be true when SESSION_COOKIE_SAMESITE is none")
    if "*" in cfg.allowed_origins:
        raise RuntimeError("CORS_ORIGINS cannot contain wildcard '*' when credentials are enabled")
    if cfg.app_env == "production":
        if cfg.app_secret_key == "development-only-change-this-secret" or len(cfg.app_secret_key) < 32:
            raise RuntimeError("APP_SECRET_KEY must be a unique secret of at least 32 characters in production")
        if not cfg.sqlalchemy_database_url.startswith("postgresql+psycopg://"):
            raise RuntimeError("Production DATABASE_URL must use PostgreSQL")
        if not cfg.session_cookie_secure:
            raise RuntimeError("SESSION_COOKIE_SECURE must be true in production")
        if not cfg.allowed_origins:
            raise RuntimeError("Production CORS_ORIGINS must specify at least one HTTPS origin")
        if any(not origin.startswith("https://") for origin in cfg.allowed_origins):
            raise RuntimeError("Production CORS_ORIGINS must contain HTTPS origins only")


settings = Settings()
validate_settings(settings)
