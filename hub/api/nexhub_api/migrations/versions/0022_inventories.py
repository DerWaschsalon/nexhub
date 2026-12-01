"""Inventar: Tasche und Lager der eigenen Charaktere

Revision: 0022
Vorgänger: 0021
"""
import sqlalchemy as sa
from alembic import op

BigID = sa.BigInteger().with_variant(sa.Integer(), "sqlite")

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "inventories",
        sa.Column("id", BigID, primary_key=True),
        sa.Column("user_id", BigID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("server_id", sa.Integer, nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("stacks", sa.JSON, nullable=False),
        sa.UniqueConstraint("user_id", "name"),
    )
    op.create_index("ix_inventories_user_id", "inventories", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_inventories_user_id", table_name="inventories")
    op.drop_table("inventories")
