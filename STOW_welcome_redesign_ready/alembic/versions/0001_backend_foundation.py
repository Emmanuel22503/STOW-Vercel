"""Create STOW foundation schema and add dispatch cost snapshots."""
from alembic import op
from sqlalchemy import inspect, Float, Column
from backend.core.database import Base
from backend.models import entities  # noqa: F401

revision = "0001_backend_foundation"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    Base.metadata.create_all(bind=bind)
    # Existing foundation databases were created before transfer cost snapshots existed.
    columns = {column["name"] for column in inspect(bind).get_columns("transfer_lines")}
    if "dispatched_unit_cost" not in columns:
        op.add_column("transfer_lines", Column("dispatched_unit_cost", Float(), nullable=False, server_default="0"))


def downgrade():
    bind = op.get_bind()
    columns = {column["name"] for column in inspect(bind).get_columns("transfer_lines")}
    if "dispatched_unit_cost" in columns:
        op.drop_column("transfer_lines", "dispatched_unit_cost")
    # The initial baseline deliberately does not drop all tables; it may be applied
    # to an existing foundation database containing user data.
