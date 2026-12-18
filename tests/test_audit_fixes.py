import os
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.core.config import Settings, normalize_database_url, validate_settings
from backend.core.database import Base, get_db
from backend.main import app, reset_login_rate_limits
from backend.models.entities import Item, Location, StockBalance, Transfer, User


@pytest.fixture
def isolated_client():
    reset_login_rate_limits()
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
    reset_login_rate_limits()


def setup_owner(client: TestClient) -> str:
    res = client.post(
        "/api/setup",
        json={
            "business_name": "STOW Trading",
            "main_store_name": "Main Store",
            "main_store_address": "Accra Central",
            "owner_name": "Ama Owner",
            "owner_username": "owner",
            "owner_email": "Owner@Example.com",
            "owner_pin": "strong-pass-123",
        },
    )
    assert res.status_code == 200, res.text
    login_res = client.post("/api/login", json={"identifier": "owner", "password": "strong-pass-123"})
    assert login_res.status_code == 200, login_res.text
    return login_res.json()["csrf_token"]


def test_frontend_pages_static_assets_and_security_headers(isolated_client):
    client, _ = isolated_client
    for path in ("/", "/welcome", "/setup", "/login", "/app", "/receive", "/privacy", "/terms", "/waybill/1/print"):
        resp = client.get(path)
        assert resp.status_code == 200, f"{path} failed with {resp.status_code}"
        assert resp.headers.get("x-content-type-options") == "nosniff"
        assert resp.headers.get("x-frame-options") == "DENY"
        assert "content-security-policy" in resp.headers

    for asset in (
        "/static/theme.js",
        "/static/style.css",
        "/static/app.js",
        "/static/qr.js",
        "/static/manifest.webmanifest",
        "/static/stow_icon.svg",
        "/static/stow_icon_light.svg",
        "/static/salcom_mark.svg",
        "/static/salcom_mark_dark.svg",
        "/static/pwa-192x192.png",
        "/static/pwa-512x512.png",
        "/static/apple-touch-icon.png",
        "/static/hero_west_africa.webp",
        "/sw.js",
    ):
        resp = client.get(asset)
        assert resp.status_code == 200, f"{asset} failed with {resp.status_code}"

    sw_resp = client.get("/sw.js")
    assert sw_resp.headers.get("service-worker-allowed") == "/"


def test_health_verifies_database(isolated_client):
    client, _ = isolated_client
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"


def test_postgres_url_normalization_and_production_validation():
    assert normalize_database_url("postgres://u:p@host:5432/db") == "postgresql+psycopg://u:p@host:5432/db"
    assert normalize_database_url("postgresql://u:p@host:5432/db") == "postgresql+psycopg://u:p@host:5432/db"
    assert normalize_database_url("postgresql+psycopg://u:p@host:5432/db") == "postgresql+psycopg://u:p@host:5432/db"

    valid_prod = Settings(
        app_env="production",
        app_secret_key="a" * 40,
        database_url="postgresql://stow:secret@db.internal:5432/stow",
        session_cookie_secure=True,
        session_cookie_samesite="lax",
        session_ttl_hours=12,
        cors_origins="https://stow.vercel.app",
    )
    validate_settings(valid_prod)

    with pytest.raises(RuntimeError, match="wildcard"):
        validate_settings(Settings(cors_origins="*"))

    with pytest.raises(RuntimeError, match="SESSION_COOKIE_SECURE"):
        validate_settings(Settings(session_cookie_samesite="none", session_cookie_secure=False))

    with pytest.raises(RuntimeError, match="HTTPS"):
        validate_settings(
            Settings(
                app_env="production",
                app_secret_key="a" * 40,
                database_url="postgresql://stow:secret@db.internal:5432/stow",
                session_cookie_secure=True,
                cors_origins="http://insecure.example.com",
            )
        )


def test_stale_session_can_relogin_and_untrusted_origin_is_blocked(isolated_client):
    client, _ = isolated_client
    token = setup_owner(client)
    # Create a second user
    headers = {"X-CSRF-Token": token}
    branch_id = client.post("/api/locations", headers=headers, json={"name": "East Legon"}).json()["id"]
    u_res = client.post(
        "/api/users",
        headers=headers,
        json={
            "full_name": "Kofi Branch",
            "username": "kofi",
            "email": "kofi@example.com",
            "role": "branch_manager",
            "location_id": branch_id,
            "pin": "kofi-pass-123",
        },
    )
    assert u_res.status_code == 200, u_res.text

    # Re-login WITHOUT sending X-CSRF-Token while owner session cookie is still present
    relogin = client.post("/api/login", json={"identifier": "kofi@example.com", "password": "kofi-pass-123"})
    assert relogin.status_code == 200, relogin.text
    assert relogin.json()["user"]["username"] == "kofi"

    # Untrusted cross-site origin must be blocked
    bad_origin = client.post(
        "/api/login",
        headers={"Origin": "https://evil.example"},
        json={"identifier": "owner", "password": "strong-pass-123"},
    )
    assert bad_origin.status_code == 403


def test_login_rate_limiting_blocks_brute_force(isolated_client):
    client, _ = isolated_client
    setup_owner(client)
    for _ in range(10):
        resp = client.post("/api/login", json={"identifier": "owner", "password": "wrong-password"})
        assert resp.status_code == 401
    blocked = client.post("/api/login", json={"identifier": "owner", "password": "wrong-password"})
    assert blocked.status_code == 429


def test_blind_count_redacts_sent_qty_for_destination_branch_and_exposes_schema_fields(isolated_client):
    client, _ = isolated_client
    token = setup_owner(client)
    headers = {"X-CSRF-Token": token}
    branch_id = client.post("/api/locations", headers=headers, json={"name": "Branch B"}).json()["id"]
    item_id = client.post(
        "/api/items",
        headers=headers,
        json={"sku": "SKU-001", "name": "Rice 5kg", "unit": "bag", "unit_cost_ghs": 100, "reorder_point": 15, "initial_stock": 10},
    ).json()["id"]

    # Verify /api/items includes low_stock, total_value_ghs, total_in_transit
    items_resp = client.get("/api/items").json()["items"]
    assert items_resp[0]["low_stock"] is True
    assert items_resp[0]["total_value_ghs"] == pytest.approx(1000.0)
    assert items_resp[0]["total_in_transit"] == pytest.approx(0.0)

    # Create branch manager
    client.post(
        "/api/users",
        headers=headers,
        json={
            "full_name": "Branch Manager",
            "username": "mgr_b",
            "role": "branch_manager",
            "location_id": branch_id,
            "pin": "branch-pass-123",
        },
    )

    # Verify /api/users includes location_name
    users_list = client.get("/api/users").json()["users"]
    mgr = next(u for u in users_list if u["username"] == "mgr_b")
    assert mgr["location_name"] == "Branch B"

    # Dispatch transfer
    dispatch = client.post(
        "/api/transfers",
        headers=headers,
        json={"origin_id": 1, "dest_id": branch_id, "lines": [{"item_id": item_id, "qty": 4}]},
    )
    assert dispatch.status_code == 200
    tid = dispatch.json()["id"]

    # Owner sees unblinded transfer with items[] & lines[], total_value_ghs, dispatched_at, handoff_code
    owner_detail = client.get(f"/api/transfers/{tid}").json()
    assert owner_detail["blinded"] is False
    assert owner_detail["total_value_ghs"] == pytest.approx(400.0)
    assert owner_detail["dispatched_at"] == owner_detail["created_at"]
    assert owner_detail["items"][0]["sent_qty"] == pytest.approx(4.0)
    assert owner_detail["items"][0]["unit"] == "bag"
    handoff = owner_detail["handoff_code"]

    # /api/locations reflects real in_transit_value_ghs for main store
    locs = client.get("/api/locations").json()["locations"]
    main_loc = next(l for l in locs if l["is_main"])
    assert main_loc["in_transit_value_ghs"] == pytest.approx(400.0)

    # Destination branch manager sees blinded transfer: sent_qty/qty_sent/total_value_ghs are None!
    bm_client = TestClient(app)
    bm_login = bm_client.post("/api/login", json={"identifier": "mgr_b", "password": "branch-pass-123"})
    assert bm_login.status_code == 200
    bm_token = bm_login.json()["csrf_token"]

    bm_detail = bm_client.get(f"/api/transfers/{tid}").json()
    assert bm_detail["blinded"] is True
    assert bm_detail["total_value_ghs"] is None
    assert bm_detail["items"][0]["sent_qty"] is None
    assert bm_detail["items"][0]["qty_sent"] is None
    assert bm_detail["handoff_code"] == handoff

    # Overview hides in-transit monetary total for branch manager
    bm_overview = bm_client.get("/api/overview").json()
    assert bm_overview["in_transit_value_ghs"] is None

    # Branch manager submits mismatched physical count (3 instead of 4)
    recv = bm_client.post(
        f"/api/transfers/{tid}/receive",
        headers={"X-CSRF-Token": bm_token},
        json={"handoff_code": handoff, "counts": {str(item_id): 3}},
    )
    assert recv.status_code == 200
    assert recv.json()["status"] == "disputed"

    # After receipt, transfer records received_by_name and variance computes total_loss_ghs = 100.0
    after = client.get(f"/api/transfers/{tid}").json()
    assert after["received_by_name"] == "Branch Manager"
    assert after["total_loss_ghs"] == pytest.approx(100.0)

    variances = client.get("/api/variances").json()["variances"]
    assert len(variances) == 1
    assert variances[0]["total_loss_ghs"] == pytest.approx(100.0)

    # Branch manager cannot authorize variance (owner-only)
    forbidden = bm_client.post(
        f"/api/variances/{variances[0]['id']}/resolve",
        headers={"X-CSRF-Token": bm_token},
        json={"reason": "Attempted unauthorized override"},
    )
    assert forbidden.status_code == 403

    # Owner authorizes variance; stock balance at destination remains untouched per business rule
    resolved = client.post(
        f"/api/variances/{variances[0]['id']}/resolve",
        headers=headers,
        json={"reason": "Confirmed 1 bag damaged in transit"},
    )
    assert resolved.status_code == 200
    # Second resolve attempt fails with 404
    dup_resolve = client.post(
        f"/api/variances/{variances[0]['id']}/resolve",
        headers=headers,
        json={"reason": "Duplicate resolve"},
    )
    assert dup_resolve.status_code == 404

    # Audit hash chain remains completely valid after full lifecycle
    verify = client.get("/api/audit/verify").json()
    assert verify["valid"] is True
    assert verify["checked"] >= 7


def test_csv_import_handles_bom_duplicates_and_export_sanitizes_formulas(isolated_client):
    client, _ = isolated_client
    token = setup_owner(client)
    headers = {"X-CSRF-Token": token}
    csv_payload = (
        "\ufeffsku, name, unit_cost_ghs, available_qty, batch_no\n"
        "DUP-1, First Item, 12.5, 5, B1\n"
        "DUP-1, Duplicate In Same CSV, 99, 1, B2\n"
        "FORM-1, =HYPERLINK(\"http://evil\"), 5, 0, \n"
    )
    imp = client.post("/api/items/import", headers=headers, json={"csv": csv_payload})
    assert imp.status_code == 200, imp.text
    assert imp.json()["created"] == 2

    exp = client.get("/api/items/export")
    assert exp.status_code == 200
    assert "'=HYPERLINK" in exp.text


def test_validation_guards_prevent_500s_and_inactive_mutations(isolated_client):
    client, Session = isolated_client
    token = setup_owner(client)
    headers = {"X-CSRF-Token": token}

    # Float IDs and invalid location IDs rejected cleanly with 400 (no 500)
    assert client.post("/api/stock-in", headers=headers, json={"item_id": 1.5, "location_id": 1, "quantity": 2}).status_code == 400
    assert client.post("/api/users", headers=headers, json={
        "full_name": "Bad Loc", "username": "badloc", "role": "branch_manager", "location_id": "abc", "pin": "valid-pass-1"
    }).status_code == 400

    # Duplicate email rejected with 409
    assert client.post("/api/users", headers=headers, json={
        "full_name": "Dup Email", "username": "dupemail", "email": "owner@example.com", "role": "dispatcher", "pin": "valid-pass-1"
    }).status_code == 409

    # String "false" for active status is parsed accurately as False (not Python truthy bool("false"))
    u2 = client.post("/api/users", headers=headers, json={
        "full_name": "Disp", "username": "disp1", "role": "dispatcher", "pin": "valid-pass-1"
    }).json()["id"]
    st = client.post(f"/api/users/{u2}/status", headers=headers, json={"active": "false"})
    assert st.status_code == 200
    with Session() as db:
        assert db.get(User, u2).active is False

    # Inactive item cannot receive stock-in
    item_id = client.post("/api/items", headers=headers, json={"name": "Inactive Test", "unit_cost_ghs": 10}).json()["id"]
    with Session() as db:
        db.get(Item, item_id).active = False
        db.commit()
    assert client.post("/api/stock-in", headers=headers, json={"item_id": item_id, "location_id": 1, "quantity": 5}).status_code == 404


def test_alembic_migrations_upgrade_and_downgrade(tmp_path):
    project_root = Path(__file__).resolve().parent.parent
    db_file = tmp_path / "alembic_test.db"
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{db_file}"
    env["APP_ENV"] = "development"

    alembic_bin = Path(os.sys.executable).parent / "alembic"
    up = subprocess.run([str(alembic_bin), "upgrade", "head"], cwd=str(project_root), env=env, capture_output=True, text=True)
    assert up.returncode == 0, up.stderr

    eng = create_engine(f"sqlite:///{db_file}")
    insp = inspect(eng)
    tables = set(insp.get_table_names())
    assert "stock_movements" in tables
    assert "login_attempts" in tables
    assert "received_by" in {c["name"] for c in insp.get_columns("transfers")}
    assert "resolution_action" in {c["name"] for c in insp.get_columns("variances")}
    uqs = {uq["name"] for uq in insp.get_unique_constraints("transfer_lines") if uq.get("name")}
    idxs = {idx["name"] for idx in insp.get_indexes("transfer_lines") if idx.get("name")}
    assert "uq_transfer_line_item" in (uqs | idxs)
    eng.dispose()

    down = subprocess.run([str(alembic_bin), "downgrade", "0001_backend_foundation"], cwd=str(project_root), env=env, capture_output=True, text=True)
    assert down.returncode == 0, down.stderr

    up_again = subprocess.run([str(alembic_bin), "upgrade", "head"], cwd=str(project_root), env=env, capture_output=True, text=True)
    assert up_again.returncode == 0, up_again.stderr


def test_vercel_build_entrypoint_and_config(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    import json

    project_root = Path(__file__).resolve().parent.parent
    res = subprocess.run(["sh", "scripts/build_vercel.sh"], cwd=str(project_root), capture_output=True, text=True)
    assert res.returncode == 0, res.stderr

    pub_dir = project_root / "public"
    for page in ("index.html", "app.html", "login.html", "setup.html", "waybill.html", "privacy.html", "terms.html", "sw.js"):
        assert (pub_dir / page).is_file(), f"Missing {page} in public/"
    assert (pub_dir / "static" / "app.js").is_file()
    assert not (pub_dir / "backend").exists()
    assert not (pub_dir / "alembic").exists()
    assert not (pub_dir / "api").exists()
    assert not (pub_dir / "stow_dev.db").exists()

    vercel_cfg = json.loads((project_root / "vercel.json").read_text())
    assert vercel_cfg["outputDirectory"] == "public"
    assert vercel_cfg["buildCommand"] == "sh scripts/build_vercel.sh"
    rewrites = {(r["source"], r["destination"]) for r in vercel_cfg["rewrites"]}
    assert ("/api/(.*)", "/api/index.py") in rewrites
    assert ("/health", "/api/index.py") in rewrites
    assert "alembic" in vercel_cfg["functions"]["api/index.py"]["includeFiles"]

    # Verify Vercel ASGI entrypoint imports cleanly
    from api.index import app as vercel_app
    assert vercel_app is app

    # Verify Vercel + Neon/Supabase auto-detection in Settings
    vercel_prod = Settings(
        vercel="1",
        vercel_env="production",
        vercel_project_production_url="stow-inventory.vercel.app",
        vercel_url="stow-inventory-preview.vercel.app",
        app_secret_key="v" * 40,
        postgres_url="postgres://user:pass@ep-pooler.neon.tech/neondb?sslmode=require",
        database_url_unpooled="postgresql://user:pass@ep-direct.neon.tech/neondb?sslmode=require",
    )
    validate_settings(vercel_prod)
    assert vercel_prod.is_vercel is True
    assert vercel_prod.app_env == "production"
    assert vercel_prod.session_cookie_secure is True
    assert vercel_prod.auto_migrate is True
    assert vercel_prod.sqlalchemy_database_url.startswith("postgresql+psycopg://user:pass@ep-pooler")
    assert vercel_prod.migrations_database_url.startswith("postgresql+psycopg://user:pass@ep-direct")
    assert vercel_prod.allowed_origins == [
        "https://stow-inventory.vercel.app",
        "https://stow-inventory-preview.vercel.app",
    ]


def test_v2_stock_out_wastage_and_movements_ledger(isolated_client):
    client, _ = isolated_client
    token = setup_owner(client)
    headers = {"X-CSRF-Token": token}

    branch_id = client.post("/api/locations", headers=headers, json={"name": "Osu Branch"}).json()["id"]
    item_id = client.post(
        "/api/items",
        headers=headers,
        json={"sku": "OIL-5L", "name": "Cooking Oil 5L", "unit": "bottle", "unit_cost_ghs": 120.50, "initial_stock": 20},
    ).json()["id"]

    # Stock-in at branch
    si = client.post(
        "/api/stock-in",
        headers=headers,
        json={"item_id": item_id, "location_id": branch_id, "quantity": 10, "unit_cost_ghs": 120.50, "note": "Opening branch delivery"},
    )
    assert si.status_code == 200

    # Create branch manager assigned to Osu Branch
    client.post(
        "/api/users",
        headers=headers,
        json={"full_name": "Esi Osu", "username": "esi_osu", "role": "branch_manager", "location_id": branch_id, "pin": "branch-pass-123"},
    )
    bm = TestClient(app)
    bm_token = bm.post("/api/login", json={"identifier": "esi_osu", "password": "branch-pass-123"}).json()["csrf_token"]
    bm_headers = {"X-CSRF-Token": bm_token}

    # Branch manager cannot deduct from Main Store (location 1)
    denied = bm.post(
        "/api/stock-out",
        headers=bm_headers,
        json={"item_id": item_id, "location_id": 1, "quantity": 1, "movement_type": "stock_out"},
    )
    assert denied.status_code == 403

    # Wastage requires a written reason
    no_reason = bm.post(
        "/api/stock-out",
        headers=bm_headers,
        json={"item_id": item_id, "location_id": branch_id, "quantity": 1, "movement_type": "wastage", "note": ""},
    )
    assert no_reason.status_code == 400

    # Insufficient stock rejected with 409
    overdraw = bm.post(
        "/api/stock-out",
        headers=bm_headers,
        json={"item_id": item_id, "location_id": branch_id, "quantity": 99, "movement_type": "stock_out"},
    )
    assert overdraw.status_code == 409

    # Valid daily stock-out (3) and wastage (1) at assigned branch
    so = bm.post(
        "/api/stock-out",
        headers=bm_headers,
        json={"item_id": item_id, "location_id": branch_id, "quantity": 3, "movement_type": "stock_out", "note": "Tuesday counter sales"},
    )
    assert so.status_code == 200
    assert so.json()["available_qty"] == pytest.approx(7.0)

    ws = bm.post(
        "/api/stock-out",
        headers=bm_headers,
        json={"item_id": item_id, "location_id": branch_id, "quantity": 1, "movement_type": "wastage", "note": "Leaking seal"},
    )
    assert ws.status_code == 200
    assert ws.json()["available_qty"] == pytest.approx(6.0)

    # Movements ledger reflects all entries cleanly
    mvs = client.get("/api/movements").json()["movements"]
    types = [m["movement_type"] for m in mvs]
    assert "wastage" in types
    assert "stock_out" in types
    assert "stock_in" in types

    ov = client.get("/api/overview").json()
    assert ov["today_stock_out_value_ghs"] == pytest.approx(482.0)
    assert ov["onboarding"]["has_branch"] is True
    assert ov["onboarding"]["has_items"] is True


def test_v2_batch_expiry_alerts_and_date_validation(isolated_client):
    from datetime import date, timedelta

    client, _ = isolated_client
    token = setup_owner(client)
    headers = {"X-CSRF-Token": token}

    # Invalid date rejected
    bad = client.post(
        "/api/items",
        headers=headers,
        json={"sku": "BAD-EXP", "name": "Bad Date", "unit_cost_ghs": 10, "expiry_date": "17-12-2026"},
    )
    assert bad.status_code == 400

    expired_date = (date.today() - timedelta(days=5)).isoformat()
    soon_date = (date.today() + timedelta(days=12)).isoformat()
    safe_date = (date.today() + timedelta(days=180)).isoformat()

    assert client.post("/api/items", headers=headers, json={"sku": "EXP-1", "name": "Expired Syrup", "unit_cost_ghs": 25, "batch_no": "B-OLD", "expiry_date": expired_date}).status_code == 200
    assert client.post("/api/items", headers=headers, json={"sku": "SOON-1", "name": "Near Expiry Milk", "unit_cost_ghs": 18, "batch_no": "B-SOON", "expiry_date": soon_date}).status_code == 200
    assert client.post("/api/items", headers=headers, json={"sku": "OK-1", "name": "Fresh Flour", "unit_cost_ghs": 40, "batch_no": "B-OK", "expiry_date": safe_date}).status_code == 200

    items = {i["sku"]: i for i in client.get("/api/items").json()["items"]}
    assert items["EXP-1"]["expiry_status"] == "expired"
    assert items["SOON-1"]["expiry_status"] == "expiring_soon"
    assert items["OK-1"]["expiry_status"] == "ok"

    ov = client.get("/api/overview").json()
    assert ov["expired_count"] == 1
    assert ov["expiring_soon_count"] == 1


def test_v2_variance_write_off_loss_and_recount_requested_paths(isolated_client):
    client, Session = isolated_client
    token = setup_owner(client)
    headers = {"X-CSRF-Token": token}

    branch_id = client.post("/api/locations", headers=headers, json={"name": "Tema Branch"}).json()["id"]
    item_a = client.post("/api/items", headers=headers, json={"sku": "ITM-A", "name": "Item A", "unit_cost_ghs": 50, "initial_stock": 20}).json()["id"]
    item_b = client.post("/api/items", headers=headers, json={"sku": "ITM-B", "name": "Item B", "unit_cost_ghs": 20, "initial_stock": 20}).json()["id"]

    # --- Path A: write_off_loss ---
    tr1 = client.post(
        "/api/transfers",
        headers=headers,
        json={"origin_id": 1, "dest_id": branch_id, "lines": [{"item_id": item_a, "qty": 10}]},
    ).json()
    assert len(tr1["handoff_code"]) == 6
    assert tr1["handoff_code"].isupper()

    r1 = client.post(
        f"/api/transfers/{tr1['id']}/receive",
        headers=headers,
        json={"handoff_code": tr1["handoff_code"], "counts": {str(item_a): 7}},
    )
    assert r1.status_code == 200
    assert r1.json()["status"] == "disputed"

    var1 = client.get("/api/variances").json()["variances"][0]
    res1 = client.post(
        f"/api/variances/{var1['id']}/resolve",
        headers=headers,
        json={"action": "write_off_loss", "reason": "3 broken during offload"},
    )
    assert res1.status_code == 200
    assert res1.json()["action"] == "write_off_loss"

    with Session() as db:
        dest_bal = db.scalar(select(StockBalance).where(StockBalance.location_id == branch_id, StockBalance.item_id == item_a))
        orig_bal = db.scalar(select(StockBalance).where(StockBalance.location_id == 1, StockBalance.item_id == item_a))
        assert dest_bal.quantity == pytest.approx(7.0)
        assert orig_bal.quantity == pytest.approx(10.0)

    writeoffs = client.get("/api/movements?movement_type=write_off_loss").json()["movements"]
    assert len(writeoffs) == 1
    assert writeoffs[0]["quantity"] == pytest.approx(3.0)
    assert writeoffs[0]["total_value_ghs"] == pytest.approx(150.0)

    # --- Path B: recount_requested (with partial match reversal so no double-crediting!) ---
    tr2 = client.post(
        "/api/transfers",
        headers=headers,
        json={
            "origin_id": 1,
            "dest_id": branch_id,
            "lines": [{"item_id": item_a, "qty": 5}, {"item_id": item_b, "qty": 10}],
        },
    ).json()
    first_code = tr2["handoff_code"]

    # First pass: Item A matches (5 == 5), Item B mismatches (8 != 10)
    r2 = client.post(
        f"/api/transfers/{tr2['id']}/receive",
        headers=headers,
        json={"handoff_code": first_code, "counts": {str(item_a): 5, str(item_b): 8}},
    )
    assert r2.status_code == 200
    assert r2.json()["status"] == "disputed"

    var2 = next(v for v in client.get("/api/variances").json()["variances"] if v["transfer_id"] == tr2["id"])
    res2 = client.post(
        f"/api/variances/{var2['id']}/resolve",
        headers=headers,
        json={"action": "recount_requested", "reason": "Recount whole pallet cleanly"},
    )
    assert res2.status_code == 200
    assert res2.json()["action"] == "recount_requested"
    new_code = res2.json()["new_handoff_code"]
    assert len(new_code) == 6
    assert new_code != first_code

    # Confirm Item A's 5 matched units from pass 1 were reversed cleanly (dest still has only 7 from tr1!)
    with Session() as db:
        dest_a = db.scalar(select(StockBalance).where(StockBalance.location_id == branch_id, StockBalance.item_id == item_a))
        orig_a = db.scalar(select(StockBalance).where(StockBalance.location_id == 1, StockBalance.item_id == item_a))
        assert dest_a.quantity == pytest.approx(7.0)
        assert orig_a.quantity == pytest.approx(5.0)

    # Old code rejected on recount
    old_code_try = client.post(
        f"/api/transfers/{tr2['id']}/receive",
        headers=headers,
        json={"handoff_code": first_code, "counts": {str(item_a): 5, str(item_b): 10}},
    )
    assert old_code_try.status_code == 403

    # Second pass with new handoff code succeeds cleanly without double-crediting!
    recount_ok = client.post(
        f"/api/transfers/{tr2['id']}/receive",
        headers=headers,
        json={"handoff_code": new_code, "counts": {str(item_a): 5, str(item_b): 10}},
    )
    assert recount_ok.status_code == 200
    assert recount_ok.json()["status"] == "verified"

    with Session() as db:
        dest_a_final = db.scalar(select(StockBalance).where(StockBalance.location_id == branch_id, StockBalance.item_id == item_a))
        dest_b_final = db.scalar(select(StockBalance).where(StockBalance.location_id == branch_id, StockBalance.item_id == item_b))
        assert dest_a_final.quantity == pytest.approx(12.0)  # 7 from tr1 + 5 from tr2
        assert dest_b_final.quantity == pytest.approx(10.0)


def test_v2_decimal_weighted_average_precision():
    from decimal import Decimal
    from backend.services.inventory import compute_line_value, compute_weighted_average_cost

    # Classic IEEE-754 float trap: 0.1 + 0.2 -> exact Decimal("0.30")
    assert compute_line_value(1, "0.10") + compute_line_value(1, "0.20") == Decimal("0.30")
    assert compute_weighted_average_cost(3, "0.10", 3, "0.20") == Decimal("0.15")


def test_setup_auto_login_and_validation(isolated_client):
    client, _ = isolated_client

    # Reject mismatched confirm password
    bad_confirm = client.post(
        "/api/setup",
        json={
            "business_name": "Salcom Trading Ltd",
            "main_store_name": "Main Store",
            "owner_name": "Kwame",
            "owner_username": "kwame",
            "owner_pin": "SecurePass123!",
            "owner_pin_confirm": "DifferentPass123!",
        },
    )
    assert bad_confirm.status_code == 400

    # Reject spaces in username
    bad_user = client.post(
        "/api/setup",
        json={
            "business_name": "Salcom Trading Ltd",
            "main_store_name": "Main Store",
            "owner_name": "Kwame",
            "owner_username": "kwame mensah",
            "owner_pin": "SecurePass123!",
            "owner_pin_confirm": "SecurePass123!",
        },
    )
    assert bad_user.status_code == 400

    # Valid setup creates workspace AND signs the owner in automatically
    ok = client.post(
        "/api/setup",
        json={
            "business_name": "Salcom Trading Ltd",
            "main_store_name": "Main Store",
            "owner_name": "Kwame",
            "owner_username": "kwame",
            "owner_pin": "SecurePass123!",
            "owner_pin_confirm": "SecurePass123!",
        },
    )
    assert ok.status_code == 200
    body = ok.json()
    assert body["ok"] is True
    assert body["user"]["username"] == "kwame"
    assert body["csrf_token"]

    # Immediate /api/me works without a second /api/login step
    me = client.get("/api/me")
    assert me.status_code == 200
    assert me.json()["business_name"] == "Salcom Trading Ltd"
    assert me.json()["user"]["role"] == "owner"


def test_change_own_password_and_csrf_rotation(isolated_client):
    client, _ = isolated_client
    csrf = setup_owner(client)
    headers = {"X-CSRF-Token": csrf}

    # Wrong current password rejected
    bad = client.post(
        "/api/auth/change-password",
        headers=headers,
        json={"current_password": "WrongPassword99", "new_password": "NewPassword99!", "confirm_password": "NewPassword99!"},
    )
    assert bad.status_code == 400

    # Same password rejected
    same = client.post(
        "/api/auth/change-password",
        headers=headers,
        json={"current_password": "strong-pass-123", "new_password": "strong-pass-123", "confirm_password": "strong-pass-123"},
    )
    assert same.status_code == 400

    # Valid password change succeeds and rotates CSRF token
    ok = client.post(
        "/api/auth/change-password",
        headers=headers,
        json={"current_password": "strong-pass-123", "new_password": "BrandNewPass456!", "confirm_password": "BrandNewPass456!"},
    )
    assert ok.status_code == 200
    new_csrf = ok.json()["csrf_token"]
    assert new_csrf and new_csrf != csrf

    # Old password fails on login; new password succeeds
    assert client.post("/api/login", json={"identifier": "owner", "password": "strong-pass-123"}).status_code == 401
    assert client.post("/api/login", json={"identifier": "owner", "password": "BrandNewPass456!"}).status_code == 200

    # Audit log chain remains valid
    verify = client.get("/api/audit/verify")
    assert verify.status_code == 200
    assert verify.json()["valid"] is True


def test_owner_reset_staff_password_clears_lockout(isolated_client):
    client, _ = isolated_client
    csrf = setup_owner(client)
    headers = {"X-CSRF-Token": csrf}

    branch_id = client.post("/api/locations", headers=headers, json={"name": "Tema Branch"}).json()["id"]
    staff_id = client.post(
        "/api/users",
        headers=headers,
        json={
            "full_name": "Ama Mensah",
            "username": "ama",
            "role": "branch_manager",
            "location_id": branch_id,
            "pin": "InitialPass123",
        },
    ).json()["id"]

    # Staff cannot call reset-password (403)
    staff_login = client.post("/api/login", json={"identifier": "ama", "password": "InitialPass123"})
    assert staff_login.status_code == 200
    staff_csrf = staff_login.json()["csrf_token"]
    forbidden = client.post(
        f"/api/users/{staff_id}/reset-password",
        headers={"X-CSRF-Token": staff_csrf},
        json={"new_password": "SelfResetPass123"},
    )
    assert forbidden.status_code == 403

    # Trigger rate-limit lockout for ama (10 failures -> 11th returns 429)
    for _ in range(10):
        r = client.post("/api/login", json={"identifier": "ama", "password": "wrong-password"})
        assert r.status_code == 401
    locked = client.post("/api/login", json={"identifier": "ama", "password": "InitialPass123"})
    assert locked.status_code == 429

    # Owner signs in and resets Ama's password -> clears lockout immediately
    owner_login = client.post("/api/login", json={"identifier": "owner", "password": "strong-pass-123"})
    assert owner_login.status_code == 200
    owner_csrf = owner_login.json()["csrf_token"]
    reset_res = client.post(
        f"/api/users/{staff_id}/reset-password",
        headers={"X-CSRF-Token": owner_csrf},
        json={"new_password": "FreshStaffPass789!", "confirm_password": "FreshStaffPass789!"},
    )
    assert reset_res.status_code == 200

    # Ama can immediately sign in with her reset password (no longer 429!)
    ama_ok = client.post("/api/login", json={"identifier": "ama", "password": "FreshStaffPass789!"})
    assert ama_ok.status_code == 200
    assert ama_ok.json()["user"]["username"] == "ama"

    # Re-login as owner and verify audit hash chain integrity
    client.post("/api/login", json={"identifier": "owner", "password": "strong-pass-123"})
    verify = client.get("/api/audit/verify")
    assert verify.status_code == 200
    assert verify.json()["valid"] is True
