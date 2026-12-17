import secrets, hashlib, hmac
from datetime import datetime, timedelta
from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError, InvalidHash, VerificationError
from sqlalchemy.orm import Session
from backend.models.entities import User
from backend.core.config import settings

_hasher = PasswordHasher()

def hash_password(password: str) -> str:
    return _hasher.hash(password)

def verify_password(password: str, encoded: str) -> bool:
    try:
        return _hasher.verify(encoded, password)
    except (VerifyMismatchError, InvalidHash, VerificationError, ValueError, TypeError):
        return False

def make_token() -> str:
    return secrets.token_urlsafe(32)

def token_digest(token: str) -> str:
    return hmac.new(settings.app_secret_key.encode(), token.encode(), hashlib.sha256).hexdigest()

def csrf_token() -> str:
    return secrets.token_urlsafe(24)
