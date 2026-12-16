import hashlib
import json
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from backend.models.entities import AuditEvent

ZERO_HASH = "0" * 64


def canonical_payload(actor_id, action, entity_type, entity_id, details):
    return json.dumps(
        {
            "actor": actor_id,
            "action": action,
            "type": entity_type,
            "id": str(entity_id),
            "details": details or {},
        },
        sort_keys=True,
        separators=(",", ":"),
    )


def record_event(
    db: Session,
    actor_id: int | None,
    action: str,
    entity_type: str,
    entity_id: int | str,
    details: dict | None = None,
):
    # Serialize chain appends on PostgreSQL. The lock is transaction-scoped and
    # therefore released automatically on commit or rollback.
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:lock_key)"), {"lock_key": 731904221})
    previous = db.scalar(select(AuditEvent).order_by(AuditEvent.id.desc()).limit(1))
    previous_hash = previous.event_hash if previous else ZERO_HASH
    payload = canonical_payload(actor_id, action, entity_type, entity_id, details)
    digest = hashlib.sha256((previous_hash + payload).encode()).hexdigest()
    event_row = AuditEvent(
        actor_id=actor_id,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id),
        details=payload,
        previous_hash=previous_hash,
        event_hash=digest,
    )
    db.add(event_row)
    # Flush immediately so multiple audit events in one transaction chain sequentially.
    db.flush()
    return event_row
