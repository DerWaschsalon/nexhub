import asyncio

from alembic import command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from nexhub_api.db import alembic_config


def sql(url: str, *statements: str) -> list:
    async def go() -> list:
        engine = create_async_engine(url)
        async with engine.begin() as conn:
            for s in statements[:-1]:
                await conn.execute(text(s))
            rows = (await conn.execute(text(statements[-1]))).all()
        await engine.dispose()
        return rows
    return asyncio.run(go())


def test_0021_fuellt_legion_aus_den_daten(tmp_path):
    url = f"sqlite+aiosqlite:///{tmp_path}/hub.db"
    command.upgrade(alembic_config(url), "0020")
    sql(url,
        # SQLite prüft den Fremdschlüssel run_id nicht, ein Run ist dafür nicht nötig.
        # Ab FORMAT 2 je Sprache, davor direkt im Profil, leer, ohne Daten
        "INSERT INTO run_characters (run_id, name, server_id, status, data) VALUES"
        " (1, 'neu', 0, 'ok', '{\"v\": 2, \"en\": {\"profile\": {\"guild\": \"Waschsalon\"}}}'),"
        " (1, 'alt', 0, 'ok', '{\"profile\": {\"guild\": \"Altgilde\"}}'),"
        " (1, 'leer', 0, 'ok', '{\"v\": 2, \"en\": {\"profile\": {\"guild\": \"\"}}}'),"
        " (1, 'offen', 0, 'offen', NULL)",
        "SELECT 1")
    command.upgrade(alembic_config(url), "0021")
    rows = sql(url, "SELECT name, guild FROM run_characters ORDER BY name")
    assert rows == [("alt", "Altgilde"), ("leer", None), ("neu", "Waschsalon"), ("offen", None)]
