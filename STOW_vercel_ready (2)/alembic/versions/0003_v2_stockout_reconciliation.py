"""STOW v2: stock movements, variance resolution action, distributed login throttling, and PostgreSQL NUMERIC precision."""

from alembic import op
import sqlalchemy as sa


revision = "0003_v2_stockout_reconciliation"
down_revision = "0002_integrity_and_receipt"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())

    # 1. Add resolution_action to variances
    var_cols = {c["name"] for c in insp.get_columns("variances")}
    if "resolution_action" not in var_cols:
        op.add_column(
            "variances",
            sa.Column("resolution_action", sa.String(length=40), nullable=False, server_default=""),
        )

    # 2. Create stock_movements table for daily stock-out, wastage, stock-in, and shrinkage write-offs
    if "stock_movements" not in tables:
        op.create_table(
            "stock_movements",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("item_id", sa.Integer(), sa.ForeignKey("items.id"), nullable=False),
            sa.Column("location_id", sa.Integer(), sa.ForeignKey("locations.id"), nullable=False),
            sa.Column("movement_type", sa.String(length=40), nullable=False),
            sa.Column("quantity", sa.Numeric(14, 4) if bind.dialect.name == "postgresql" else sa.Float(), nullable=False),
            sa.Column("unit_cost_ghs", sa.Numeric(14, 2) if bind.dialect.name == "postgresql" else sa.Float(), nullable=False, server_default="0"),
            sa.Column("total_value_ghs", sa.Numeric(14, 2) if bind.dialect.name == "postgresql" else sa.Float(), nullable=False, server_default="0"),
            sa.Column("reason", sa.String(length=255), nullable=False, server_default=""),
            sa.Column("reference", sa.String(length=120), nullable=False, server_default=""),
            sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("created_at", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_stock_movements_item_id", "stock_movements", ["item_id"])
        op.create_index("ix_stock_movements_location_id", "stock_movements", ["location_id"])
        op.create_index("ix_stock_movements_movement_type", "stock_movements", ["movement_type"])
        op.create_index("ix_stock_movements_created_at", "stock_movements", ["created_at"])
        op.create_index("ix_stock_movements_loc_created", "stock_movements", ["location_id", "created_at"])

    # 3. Create login_attempts table for distributed serverless login rate limiting
    if "login_attempts" not in tables:
        op.create_table(
            "login_attempts",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("key", sa.String(length=200), nullable=False),
            sa.Column("attempted_at", sa.DateTime(), nullable=False),
        )
        op.create_index("ix_login_attempts_key", "login_attempts", ["key"])
        op.create_index("ix_login_attempts_attempted_at", "login_attempts", ["attempted_at"])
        op.create_index("ix_login_attempts_key_time", "login_attempts", ["key", "attempted_at"])

    # 4. Upgrade PostgreSQL monetary columns to exact NUMERIC(14, 2) safely
    if bind.dialect.name == "postgresql":
        op.execute("ALTER TABLE items ALTER COLUMN unit_cost_ghs TYPE NUMERIC(14, 2) USING ROUND(unit_cost_ghs::numeric, 2)")
        op.execute("ALTER TABLE stock_balances ALTER COLUMN average_cost TYPE NUMERIC(14, 2) USING ROUND(average_cost::numeric, 2)")
        op.execute("ALTER TABLE transfer_lines ALTER COLUMN dispatched_unit_cost TYPE NUMERIC(14, 2) USING ROUND(dispatched_unit_cost::numeric, 2)")


def downgrade():
    bind = op.get_bind()
    insp = sa.inspect(bind)
    tables = set(insp.get_table_names())

    if bind.dialect.name == "postgresql":
        op.execute("ALTER TABLE transfer_lines ALTER COLUMN dispatched_unit_cost TYPE DOUBLE PRECISION USING dispatched_unit_cost::double precision")
        op.execute("ALTER TABLE stock_balances ALTER COLUMN average_cost TYPE DOUBLE PRECISION USING average_cost::double precision")
        op.execute("ALTER TABLE items ALTER COLUMN unit_cost_ghs TYPE DOUBLE PRECISION USING unit_cost_ghs::double precision")

    if "login_attempts" in tables:
        op.drop_table("login_attempts")
    if "stock_movements" in tables:
        op.drop_table("stock_movements")

    var_cols = {c["name"] for c in insp.get_columns("variances")}
    if "resolution_action" in var_cols:
        if bind.dialect.name == "sqlite":
            with op.batch_alter_table("variances") as batch_op:
                batch_op.drop_column("resolution_action")
        else:
            op.drop_column("variances", "resolution_action")
