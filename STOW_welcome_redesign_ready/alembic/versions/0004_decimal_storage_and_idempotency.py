"""Align persisted inventory precision and make offline draft retries idempotent."""

from alembic import op
import sqlalchemy as sa

revision = "0004_decimal_storage_and_idempotency"
down_revision = "0003_v2_stockout_reconciliation"
branch_labels = None
depends_on = None


def _type_is_numeric(column_type):
    return isinstance(column_type, sa.Numeric)


def _alter_numeric(table, column, precision, scale):
    bind = op.get_bind()
    column_info = next(c for c in sa.inspect(bind).get_columns(table) if c["name"] == column)
    if _type_is_numeric(column_info["type"]):
        return
    target = sa.Numeric(precision, scale)
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table(table) as batch:
            batch.alter_column(column, existing_type=column_info["type"], type_=target)
    else:
        op.alter_column(
            table,
            column,
            existing_type=column_info["type"],
            type_=target,
            postgresql_using=f"ROUND({column}::numeric, {scale})",
        )


def upgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    # Quantities are stored to four decimal places; monetary unit values to two.
    for table, column, precision, scale in (
        ("items", "unit_cost_ghs", 14, 2),
        ("items", "reorder_point", 14, 4),
        ("stock_balances", "quantity", 14, 4),
        ("stock_balances", "average_cost", 14, 2),
        ("stock_movements", "quantity", 14, 4),
        ("stock_movements", "unit_cost_ghs", 14, 2),
        ("stock_movements", "total_value_ghs", 14, 2),
        ("transfer_lines", "qty_sent", 14, 4),
        ("transfer_lines", "qty_received", 14, 4),
        ("transfer_lines", "dispatched_unit_cost", 14, 2),
    ):
        _alter_numeric(table, column, precision, scale)

    transfer_columns = {c["name"] for c in inspector.get_columns("transfers")}
    if "receipt_request_key" not in transfer_columns:
        op.add_column("transfers", sa.Column("receipt_request_key", sa.String(100), nullable=True))

    movement_columns = {c["name"] for c in sa.inspect(bind).get_columns("stock_movements")}
    if "idempotency_key" not in movement_columns:
        op.add_column("stock_movements", sa.Column("idempotency_key", sa.String(100), nullable=True))
    existing_indexes = {i["name"] for i in sa.inspect(bind).get_indexes("stock_movements")}
    if "uq_stock_movements_idempotency_key" not in existing_indexes:
        op.create_index("uq_stock_movements_idempotency_key", "stock_movements", ["idempotency_key"], unique=True)


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_indexes = {i["name"] for i in inspector.get_indexes("stock_movements")}
    if "uq_stock_movements_idempotency_key" in existing_indexes:
        op.drop_index("uq_stock_movements_idempotency_key", table_name="stock_movements")

    movement_columns = {c["name"] for c in sa.inspect(bind).get_columns("stock_movements")}
    if "idempotency_key" in movement_columns:
        if bind.dialect.name == "sqlite":
            with op.batch_alter_table("stock_movements") as batch:
                batch.drop_column("idempotency_key")
        else:
            op.drop_column("stock_movements", "idempotency_key")

    transfer_columns = {c["name"] for c in sa.inspect(bind).get_columns("transfers")}
    if "receipt_request_key" in transfer_columns:
        if bind.dialect.name == "sqlite":
            with op.batch_alter_table("transfers") as batch:
                batch.drop_column("receipt_request_key")
        else:
            op.drop_column("transfers", "receipt_request_key")

    for table, column, precision, scale in (
        ("transfer_lines", "dispatched_unit_cost", 14, 2),
        ("transfer_lines", "qty_received", 14, 4),
        ("transfer_lines", "qty_sent", 14, 4),
        ("stock_movements", "total_value_ghs", 14, 2),
        ("stock_movements", "unit_cost_ghs", 14, 2),
        ("stock_movements", "quantity", 14, 4),
        ("stock_balances", "average_cost", 14, 2),
        ("stock_balances", "quantity", 14, 4),
        ("items", "reorder_point", 14, 4),
        ("items", "unit_cost_ghs", 14, 2),
    ):
        bind = op.get_bind()
        info = next(c for c in sa.inspect(bind).get_columns(table) if c["name"] == column)
        if not _type_is_numeric(info["type"]):
            continue
        if bind.dialect.name == "sqlite":
            with op.batch_alter_table(table) as batch:
                batch.alter_column(column, existing_type=info["type"], type_=sa.Float())
        else:
            op.alter_column(
                table,
                column,
                existing_type=info["type"],
                type_=sa.Float(),
                postgresql_using=f"{column}::double precision",
            )
