"""Marktpreise je Server und Gegenstand (aion2.exchange) für den Marktwert im Inventar

Revision: 0023
Vorgänger: 0022
"""
import sqlalchemy as sa
from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "market_prices",
        sa.Column("server_id", sa.Integer, primary_key=True, autoincrement=False),
        sa.Column("item_id", sa.BigInteger, primary_key=True, autoincrement=False),
        sa.Column("price", sa.BigInteger, nullable=True),
        sa.Column("listings", sa.Integer, nullable=False),
        sa.Column("server_name", sa.String(40), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("market_prices")
