from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import math
import secrets
from fastapi import HTTPException

_MONEY_Q = Decimal("0.01")
_QTY_Q = Decimal("0.0001")
# Excludes ambiguous characters (0, O, 1, I, L) for fast error-free manual entry on mobile
_HANDOFF_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"


def to_decimal(value, default: str = "0") -> Decimal:
    if value is None or (isinstance(value, str) and not value.strip()):
        return Decimal(default)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise HTTPException(400, "Numeric value must be finite.")
        return value
    if isinstance(value, bool):
        raise HTTPException(400, "Invalid numeric value.")
    try:
        d = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise HTTPException(400, "Numeric value must be valid.") from exc
    if not d.is_finite():
        raise HTTPException(400, "Numeric value must be finite.")
    return d


def quantize_money(value) -> Decimal:
    return to_decimal(value).quantize(_MONEY_Q, rounding=ROUND_HALF_UP)


def quantize_qty(value) -> Decimal:
    return to_decimal(value).quantize(_QTY_Q, rounding=ROUND_HALF_UP)


def money_float(value) -> float:
    return float(quantize_money(value))


def qty_float(value) -> float:
    return float(quantize_qty(value))


def compute_weighted_average_cost(old_qty, old_avg_cost, incoming_qty, incoming_cost) -> Decimal:
    oq = quantize_qty(old_qty)
    oc = to_decimal(old_avg_cost)
    iq = quantize_qty(incoming_qty)
    ic = to_decimal(incoming_cost)
    total_qty = oq + iq
    if total_qty <= Decimal("0"):
        return quantize_money(ic)
    weighted = ((oq * oc) + (iq * ic)) / total_qty
    return weighted.quantize(_MONEY_Q, rounding=ROUND_HALF_UP)


def compute_line_value(qty, unit_cost) -> Decimal:
    return (quantize_qty(qty) * to_decimal(unit_cost)).quantize(_MONEY_Q, rounding=ROUND_HALF_UP)


def generate_short_handoff_code(length: int = 6) -> str:
    """Generate a high-readability 6-character uppercase handoff code (e.g. K7M4P9)."""
    return "".join(secrets.choice(_HANDOFF_ALPHABET) for _ in range(length))


def finite_number(value, label: str, minimum: float | None = None, maximum: float | None = None) -> float:
    if isinstance(value, bool):
        raise HTTPException(400, f"{label} must be a valid number.")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, f"{label} must be a valid number.") from exc
    if not math.isfinite(parsed):
        raise HTTPException(400, f"{label} must be a finite number.")
    if minimum is not None and parsed < minimum:
        raise HTTPException(400, f"{label} must be at least {minimum}.")
    if maximum is not None and parsed > maximum:
        raise HTTPException(400, f"{label} must be at most {maximum}.")
    return parsed


def positive_int(value, label: str) -> int:
    if isinstance(value, bool):
        raise HTTPException(400, f"{label} must be a positive integer.")
    if isinstance(value, float):
        raise HTTPException(400, f"{label} must be a positive integer.")
    try:
        parsed = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise HTTPException(400, f"{label} must be a positive integer.") from exc
    if parsed <= 0:
        raise HTTPException(400, f"{label} must be a positive integer.")
    return parsed


def clean_str(value, label: str, *, required: bool = False, max_len: int = 255) -> str:
    if value is None:
        cleaned = ""
    elif isinstance(value, (dict, list)):
        raise HTTPException(400, f"{label} must be text.")
    else:
        cleaned = str(value).strip()
    if required and not cleaned:
        raise HTTPException(400, f"{label} is required.")
    if len(cleaned) > max_len:
        raise HTTPException(400, f"{label} must be at most {max_len} characters.")
    return cleaned


def parse_bool(value, label: str) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        norm = value.strip().lower()
        if norm in {"true", "1", "yes"}:
            return True
        if norm in {"false", "0", "no"}:
            return False
    raise HTTPException(400, f"{label} must be true or false.")


def csv_safe(value) -> str:
    text_val = "" if value is None else str(value)
    if text_val and text_val[0] in ("=", "+", "@", "\t", "\r"):
        return "'" + text_val
    return text_val


def validate_iso_date(value, label: str = "Expiry date") -> str:
    cleaned = clean_str(value, label, max_len=20)
    if not cleaned:
        return ""
    try:
        parsed = date.fromisoformat(cleaned)
    except ValueError as exc:
        raise HTTPException(400, f"{label} must use YYYY-MM-DD format.") from exc
    return parsed.isoformat()


def expiry_status_for_date(expiry_date_str: str | None) -> tuple[str, int | None]:
    """Return (status, days_to_expiry) where status is none | ok | expiring_soon | expired."""
    cleaned = (expiry_date_str or "").strip()
    if not cleaned:
        return "none", None
    try:
        exp = date.fromisoformat(cleaned)
    except ValueError:
        return "none", None
    today = datetime.now(timezone.utc).date()
    delta = (exp - today).days
    if delta < 0:
        return "expired", delta
    if delta <= 30:
        return "expiring_soon", delta
    return "ok", delta
