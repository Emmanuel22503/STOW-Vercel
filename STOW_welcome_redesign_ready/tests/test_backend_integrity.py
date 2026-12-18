import math
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Numeric, create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.main import app, finite_number
from backend.core.database import Base, get_db
from backend.core.security import hash_password
from backend.models.entities import User, Location, Item, StockBalance, StockMovement, TransferLine, Transfer, Variance


@pytest.fixture
def isolated_client():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        yield client, TestingSession
    app.dependency_overrides.clear()
    Base.metadata.drop_all(engine)
    engine.dispose()


def login(client, username="owner", password="password-123"):
    response = client.post("/api/login", json={"identifier": username, "password": password})
    assert response.status_code == 200, response.text
    return response.json()["csrf_token"]


def test_setup_enforces_minimum_password(isolated_client):
    client, _ = isolated_client
    response = client.post("/api/setup", json={
        "business_name": "STOW", "main_store_name": "Main", "owner_name": "Owner",
        "owner_username": "owner", "owner_pin": "1234"
    })
    assert response.status_code == 400


def test_stock_in_uses_purchase_cost_and_rejects_non_finite(isolated_client):
    client, _ = isolated_client
    setup = client.post("/api/setup", json={
        "business_name": "STOW", "main_store_name": "Main", "owner_name": "Owner",
        "owner_username": "owner", "owner_pin": "password-123"
    })
    assert setup.status_code == 200
    token = login(client)
    headers = {"X-CSRF-Token": token}
    item = client.post("/api/items", headers=headers, json={"name": "Test item", "unit_cost_ghs": 10, "initial_stock": 10})
    assert item.status_code == 200, item.text
    item_id = item.json()["id"]
    loc_id = 1
    rejected = client.post("/api/stock-in", headers=headers, json={"item_id": item_id, "location_id": loc_id, "quantity": "NaN", "unit_cost_ghs": 20})
    assert rejected.status_code == 400
    received = client.post("/api/stock-in", headers=headers, json={"item_id": item_id, "location_id": loc_id, "quantity": 10, "unit_cost_ghs": 20})
    assert received.status_code == 200, received.text
    assert received.json()["average_cost"] == pytest.approx(15.0)


def test_transfer_snapshots_cost_and_duplicate_receipt_is_rejected(isolated_client):
    client, Session = isolated_client
    client.post("/api/setup", json={
        "business_name": "STOW", "main_store_name": "Main", "owner_name": "Owner",
        "owner_username": "owner", "owner_pin": "password-123"
    })
    token = login(client)
    headers = {"X-CSRF-Token": token}
    item = client.post("/api/items", headers=headers, json={"name": "Test item", "unit_cost_ghs": 10, "initial_stock": 10})
    item_id = item.json()["id"]
    dest = client.post("/api/locations", headers=headers, json={"name": "Branch B"})
    assert dest.status_code == 200
    dispatch = client.post("/api/transfers", headers=headers, json={
        "origin_id": 1, "dest_id": dest.json()["id"], "lines": [{"item_id": item_id, "qty": 4}]
    })
    assert dispatch.status_code == 200, dispatch.text
    transfer_id = dispatch.json()["id"]
    detail = client.get(f"/api/transfers/{transfer_id}")
    handoff = detail.json()["handoff_code"]
    # Change the source balance's current cost after dispatch. The waybill must retain its snapshot.
    with Session() as db:
        line = db.scalar(select(TransferLine).where(TransferLine.transfer_id == transfer_id))
        assert line.dispatched_unit_cost == pytest.approx(10.0)
        balance = db.scalar(select(StockBalance).where(StockBalance.item_id == item_id, StockBalance.location_id == 1))
        balance.average_cost = 99
        db.commit()
    receipt = client.post(f"/api/transfers/{transfer_id}/receive", headers=headers, json={
        "handoff_code": handoff, "counts": {str(item_id): 4}
    })
    assert receipt.status_code == 200, receipt.text
    duplicate = client.post(f"/api/transfers/{transfer_id}/receive", headers=headers, json={
        "handoff_code": handoff, "counts": {str(item_id): 4}
    })
    assert duplicate.status_code == 409
    with Session() as db:
        destination_balance = db.scalar(select(StockBalance).where(StockBalance.item_id == item_id, StockBalance.location_id == dest.json()["id"]))
        assert destination_balance.quantity == pytest.approx(4)
        assert destination_balance.average_cost == pytest.approx(10)


def test_finite_number_rejects_nan_and_infinity():
    for value in (float("nan"), float("inf"), float("-inf"), "NaN", "Infinity"):
        with pytest.raises(Exception):
            finite_number(value, "quantity", minimum=0)
    assert finite_number("2.5", "quantity", minimum=0) == 2.5


def test_destination_branch_can_view_handoff_and_variances_are_scoped(isolated_client):
    client, Session = isolated_client
    client.post("/api/setup", json={
        "business_name": "STOW", "main_store_name": "Main", "owner_name": "Owner",
        "owner_username": "owner", "owner_pin": "password-123"
    })
    owner_token = login(client)
    owner_headers = {"X-CSRF-Token": owner_token}
    branch_b = client.post("/api/locations", headers=owner_headers, json={"name": "Branch B"}).json()["id"]
    branch_c = client.post("/api/locations", headers=owner_headers, json={"name": "Branch C"}).json()["id"]
    item_id = client.post("/api/items", headers=owner_headers, json={"name": "Counted item", "initial_stock": 8}).json()["id"]
    dispatch = client.post("/api/transfers", headers=owner_headers, json={
        "origin_id": 1, "dest_id": branch_b, "lines": [{"item_id": item_id, "qty": 4}]
    }).json()
    transfer_id = dispatch["id"]
    handoff = client.get(f"/api/transfers/{transfer_id}").json()["handoff_code"]
    with Session() as db:
        db.add(User(full_name="Branch B Manager", username="manager-b", password_hash=hash_password("password-456"), role="branch_manager", location_id=branch_b))
        db.add(User(full_name="Branch C Manager", username="manager-c", password_hash=hash_password("password-789"), role="branch_manager", location_id=branch_c))
        db.commit()

    destination_client = TestClient(app)
    destination_login = destination_client.post("/api/login", json={"identifier": "manager-b", "password": "password-456"})
    assert destination_login.status_code == 200
    destination_detail = destination_client.get(f"/api/transfers/{transfer_id}").json()
    assert destination_detail["handoff_code"] == handoff

    mismatch = client.post(f"/api/transfers/{transfer_id}/receive", headers=owner_headers, json={
        "handoff_code": handoff, "counts": {str(item_id): 3}
    })
    assert mismatch.status_code == 200
    destination_variances = destination_client.get("/api/variances").json()["variances"]
    assert len(destination_variances) == 1

    unrelated_client = TestClient(app)
    unrelated_login = unrelated_client.post("/api/login", json={"identifier": "manager-c", "password": "password-789"})
    assert unrelated_login.status_code == 200
    unrelated_detail = unrelated_client.get(f"/api/transfers/{transfer_id}")
    assert unrelated_detail.status_code == 403
    assert unrelated_client.get("/api/variances").json()["variances"] == []


def test_audit_chain_detects_metadata_tampering(isolated_client):
    client, Session = isolated_client
    client.post("/api/setup", json={
        "business_name": "STOW", "main_store_name": "Main", "owner_name": "Owner",
        "owner_username": "owner", "owner_pin": "password-123"
    })
    token = login(client)
    with Session() as db:
        owner = db.scalar(select(User).where(User.username == "owner"))
        from backend.core.audit import record_event
        from backend.models.entities import AuditEvent
        record_event(db, owner.id, "test_event", "test", "1", {"ok": True})
        db.commit()
    verify = client.get("/api/audit/verify")
    assert verify.status_code == 200
    assert verify.json() == {"valid": True, "checked": 2}
    with Session() as db:
        event = db.scalar(select(AuditEvent).where(AuditEvent.action == "test_event"))
        event.action = "tampered_event"
        db.commit()
    verify = client.get("/api/audit/verify")
    assert verify.json()["valid"] is False


def test_item_search_filters_name_sku_and_category(isolated_client):
    client, _ = isolated_client
    client.post("/api/setup", json={
        "business_name": "STOW", "main_store_name": "Main", "owner_name": "Owner",
        "owner_username": "owner", "owner_pin": "password-123"
    })
    token = login(client)
    headers = {"X-CSRF-Token": token}
    client.post("/api/items", headers=headers, json={"name": "Orange Juice", "sku": "DRINK-01", "category": "Beverages"})
    client.post("/api/items", headers=headers, json={"name": "Rice", "sku": "FOOD-01", "category": "Grains"})
    assert [x["name"] for x in client.get("/api/items?q=orange").json()["items"]] == ["Orange Juice"]
    assert [x["name"] for x in client.get("/api/items?q=food-01").json()["items"]] == ["Rice"]
    assert [x["name"] for x in client.get("/api/items?q=beverages").json()["items"]] == ["Orange Juice"]


def test_stock_in_offline_draft_retry_is_idempotent(isolated_client):
    client, Session = isolated_client
    client.post("/api/setup", json={
        "business_name": "STOW", "main_store_name": "Main", "owner_name": "Owner",
        "owner_username": "owner", "owner_pin": "password-123"
    })
    token = login(client)
    headers = {"X-CSRF-Token": token, "Idempotency-Key": "draft_stockin_once_001"}
    item = client.post("/api/items", headers={"X-CSRF-Token": token}, json={"name": "Test item", "unit_cost_ghs": 2}).json()
    payload = {"item_id": item["id"], "location_id": 1, "quantity": 5, "unit_cost_ghs": 3}
    first = client.post("/api/stock-in", headers=headers, json=payload)
    second = client.post("/api/stock-in", headers=headers, json=payload)
    assert first.status_code == 200 and second.status_code == 200
    assert second.json().get("replayed") is True
    with Session() as db:
        balance = db.scalar(select(StockBalance).where(StockBalance.item_id == item["id"], StockBalance.location_id == 1))
        movement_count = len(db.scalars(select(StockMovement).where(StockMovement.idempotency_key == "draft_stockin_once_001")).all())
        assert balance.quantity == pytest.approx(5)
        assert movement_count == 1


def test_stock_out_offline_draft_retry_is_idempotent(isolated_client):
    client, Session = isolated_client
    client.post("/api/setup", json={
        "business_name": "STOW", "main_store_name": "Main", "owner_name": "Owner",
        "owner_username": "owner", "owner_pin": "password-123"
    })
    token = login(client)
    headers = {"X-CSRF-Token": token}
    item = client.post("/api/items", headers=headers, json={"name": "Test item", "unit_cost_ghs": 2, "initial_stock": 10}).json()
    payload = {"item_id": item["id"], "location_id": 1, "quantity": 2, "movement_type": "stock_out", "note": "Daily sales"}
    first = client.post("/api/stock-out", headers={**headers, "Idempotency-Key": "draft_stockout_once_001"}, json=payload)
    second = client.post("/api/stock-out", headers={**headers, "Idempotency-Key": "draft_stockout_once_001"}, json=payload)
    assert first.status_code == 200 and second.status_code == 200
    assert second.json().get("replayed") is True
    with Session() as db:
        balance = db.scalar(select(StockBalance).where(StockBalance.item_id == item["id"], StockBalance.location_id == 1))
        assert balance.quantity == pytest.approx(8)
        assert len(db.scalars(select(StockMovement).where(StockMovement.idempotency_key == "draft_stockout_once_001")).all()) == 1


def test_transfer_receive_offline_draft_retry_is_idempotent(isolated_client):
    client, Session = isolated_client
    client.post("/api/setup", json={
        "business_name": "STOW", "main_store_name": "Main", "owner_name": "Owner",
        "owner_username": "owner", "owner_pin": "password-123"
    })
    token = login(client)
    headers = {"X-CSRF-Token": token}
    item = client.post("/api/items", headers=headers, json={"name": "Test item", "unit_cost_ghs": 2, "initial_stock": 10}).json()
    dest = client.post("/api/locations", headers=headers, json={"name": "Branch B"}).json()
    transfer = client.post("/api/transfers", headers=headers, json={"origin_id": 1, "dest_id": dest["id"], "lines": [{"item_id": item["id"], "qty": 4}]}).json()
    handoff = client.get(f"/api/transfers/{transfer['id']}").json()["handoff_code"]
    receive_headers = {**headers, "Idempotency-Key": "draft_receive_once_001"}
    payload = {"handoff_code": handoff, "counts": {str(item["id"]): 4}}
    first = client.post(f"/api/transfers/{transfer['id']}/receive", headers=receive_headers, json=payload)
    second = client.post(f"/api/transfers/{transfer['id']}/receive", headers=receive_headers, json=payload)
    assert first.status_code == 200 and second.status_code == 200
    assert second.json().get("replayed") is True
    with Session() as db:
        balance = db.scalar(select(StockBalance).where(StockBalance.item_id == item["id"], StockBalance.location_id == dest["id"]))
        assert balance.quantity == pytest.approx(4)


def test_inventory_precision_columns_use_numeric_types():
    from backend.models.entities import StockMovement
    assert isinstance(Item.__table__.c.unit_cost_ghs.type, Numeric)
    assert isinstance(Item.__table__.c.reorder_point.type, Numeric)
    assert isinstance(StockBalance.__table__.c.quantity.type, Numeric)
    assert isinstance(StockBalance.__table__.c.average_cost.type, Numeric)
    assert isinstance(StockMovement.__table__.c.quantity.type, Numeric)
    assert isinstance(TransferLine.__table__.c.qty_sent.type, Numeric)
    assert isinstance(TransferLine.__table__.c.dispatched_unit_cost.type, Numeric)
