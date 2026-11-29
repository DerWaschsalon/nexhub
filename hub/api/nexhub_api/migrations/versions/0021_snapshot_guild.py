"""Momentaufnahmen: Legion als eigene Spalte, aus den gespeicherten Daten gefüllt

Revision: 0021
Vorgänger: 0020
"""
import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None

TABLES = ("run_characters", "characters")


def upgrade() -> None:
    for name in TABLES:
        op.add_column(name, sa.Column("guild", sa.String(64), nullable=True))
        table = sa.table(name, sa.column("data", sa.JSON), sa.column("guild", sa.String))
        # wie aion2.guild(): ab FORMAT 2 je Sprache (englisch), davor direkt im Profil; leer heißt keine Legion
        guild = sa.func.coalesce(table.c.data["en"]["profile"]["guild"].as_string(),
                                 table.c.data["profile"]["guild"].as_string())
        op.execute(table.update().where(table.c.data.is_not(None)).values(guild=sa.func.nullif(guild, "")))


def downgrade() -> None:
    for name in TABLES:
        op.drop_column(name, "guild")
