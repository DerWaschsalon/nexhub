"""Beute: Gegenstandsdaten aus der offiziellen Datenbank

Revision: 0020
Vorgänger: 0019
"""
import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "items",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=False),
        sa.Column("name_de", sa.String(200), nullable=True),
        sa.Column("name_en", sa.String(200), nullable=False),
        sa.Column("icon", sa.String(300), nullable=False),
        sa.Column("grade", sa.String(20), nullable=False),
        sa.Column("category", sa.String(80), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("items")
