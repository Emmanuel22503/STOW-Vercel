"""Add transfer receipt actor tracking and transfer line uniqueness constraint."""
from alembic import op
from sqlalchemy import inspect, Column, Integer, ForeignKey

revision = "0002_integrity_and_receipt"
down_revision = "0001_backend_foundation"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    inspector = inspect(bind)

    transfer_columns = {col["name"] for col in inspector.get_columns("transfers")}
    if "received_by" not in transfer_columns:
        if bind.dialect.name == "sqlite":
            with op.batch_alter_table("transfers") as batch_op:
                batch_op.add_column(Column("received_by", Integer(), nullable=True))
        else:
            op.add_column(
                "transfers",
                Column("received_by", Integer(), ForeignKey("users.id"), nullable=True),
            )

    existing_uqs = {uq["name"] for uq in inspector.get_unique_constraints("transfer_lines") if uq.get("name")}
    existing_idxs = {idx["name"] for idx in inspector.get_indexes("transfer_lines") if idx.get("name")}
    if "uq_transfer_line_item" not in existing_uqs and "uq_transfer_line_item" not in existing_idxs:
        if bind.dialect.name == "sqlite":
            op.create_index("uq_transfer_line_item", "transfer_lines", ["transfer_id", "item_id"], unique=True)
        else:
            op.create_unique_constraint("uq_transfer_line_item", "transfer_lines", ["transfer_id", "item_id"])


def downgrade():
    bind = op.get_bind()
    inspector = inspect(bind)

    existing_uqs = {uq["name"] for uq in inspector.get_unique_constraints("transfer_lines") if uq.get("name")}
    existing_idxs = {idx["name"] for idx in inspector.get_indexes("transfer_lines") if idx.get("name")}
    if "uq_transfer_line_item" in existing_uqs:
        if bind.dialect.name == "sqlite":
            with op.batch_alter_table("transfer_lines") as batch_op:
                batch_op.drop_constraint("uq_transfer_line_item", type_="unique")
        else:
            op.drop_constraint("uq_transfer_line_item", "transfer_lines", type_="unique")
    elif "uq_transfer_line_item" in existing_idxs:
        op.drop_index("uq_transfer_line_item", table_name="transfer_lines")

    transfer_columns = {col["name"] for col in inspector.get_columns("transfers")}
    if "received_by" in transfer_columns:
        if bind.dialect.name == "sqlite":
            with op.batch_alter_table("transfers") as batch_op:
                batch_op.drop_column("received_by")
        else:
            op.drop_column("transfers", "received_by")
