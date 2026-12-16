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

    for asset in ("/static/style.css", "/static/app.js", "/static/manifest.webmanifest", "/static/stow_icon.svg", "/sw.js"):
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
    assert "received_by" in {c["name"] for c in insp.get_columns("transfers")}
    uqs = {uq["name"] for uq in insp.get_unique_constraints("transfer_lines") if uq.get("name")}
    idxs = {idx["name"] for idx in insp.get_indexes("transfer_lines") if idx.get("name")}
    assert "uq_transfer_line_item" in (uqs | idxs)
    eng.dispose()

    down = subprocess.run([str(alembic_bin), "downgrade", "0001_backend_foundation"], cwd=str(project_root), env=env, capture_output=True, text=True)
    assert down.returncode == 0, down.stderr

    up_again = subprocess.run([str(alembic_bin), "upgrade", "head"], cwd=str(project_root), env=env, capture_output=True, text=True)
    assert up_again.returncode == 0, up_again.stderr


def test_vercel_build_entrypoint_and_config():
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

