"""Marktpreise für das Inventar, von aion2.exchange (offene Lese-API, https://aion2.exchange/api/docs).

Einmal pro Stunde fragt der Hub für jeden Server, auf dem ein gemeldetes Inventar liegt, die handelbaren Gegenstände
dieser Inventare ab (`/api/items?keys=…&server=…`, höchstens 100 je Anfrage) und speichert je Server und Gegenstand
den günstigsten Stückpreis. Gegenstände, die aion2.exchange nicht führt oder die gerade niemand anbietet, bekommen
keinen Preis. aion2.exchange zählt Server mit eigener Nummer (`server_id`), das Spiel mit `game_server_key`
(1301 = Siel EU); die Zuordnung kommt aus `/api/servers`.

Nie im Anfragepfad: nur der Hintergrundabruf (MarketFetcher.run) ruft aion2.exchange auf. Ist die Seite nicht
erreichbar, bleiben die letzten Preise mit ihrem Zeitpunkt stehen.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import BigInteger, DateTime, Integer, String, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from ...models import Base
from .items import Item

log = logging.getLogger(__name__)

BASE = "https://aion2.exchange/api"
SOURCE = "https://aion2.exchange/"
HEADERS = {"User-Agent": "NexHub (https://github.com/DerWaschsalon/nexhub)"}
TICK = timedelta(hours=1)
START_DELAY_SECONDS = 60  # erst nach dem Start des Hubs; ein Abbruch beim Beenden trifft so die Pause, keine Abfrage
TIMEOUT = 15.0
CHUNK = 100  # mehr Schlüssel nimmt /api/items nicht an
PAUSE_SECONDS = 1.0


def tradable(name: str | None) -> bool:
    """Gebundene Gegenstände tragen „(Bound)“ im Namen und lassen sich nicht verkaufen."""
    return not (name or "").rstrip().endswith("(Bound)")


class MarketPrice(Base):
    """Günstigstes Angebot je Stück eines Gegenstands auf einem Server (Spiel-Nummer), None: kein Angebot."""

    __tablename__ = "market_prices"

    server_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    item_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    price: Mapped[int | None] = mapped_column(BigInteger)
    listings: Mapped[int] = mapped_column(Integer, default=0)
    server_name: Mapped[str | None] = mapped_column(String(40))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def _price(row: dict) -> tuple[int | None, int]:
    """(Preis, Angebote) aus einem Eintrag von /api/items; ohne aktuelles Angebot kein Preis."""
    price, listings = row.get("price"), row.get("listings")
    listings = listings if isinstance(listings, int) and listings > 0 else 0
    if not row.get("listed") or not listings or not isinstance(price, int | float) or price <= 0:
        return None, 0
    return int(round(price)), listings


class MarketFetcher:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], http: httpx.AsyncClient,
                 pause: float = PAUSE_SECONDS) -> None:
        self.sessionmaker, self.http, self.pause = sessionmaker, http, pause

    async def run(self) -> None:
        """Läuft, bis der Hub beendet wird: eine Minute nach dem Start und danach jede Stunde."""
        await asyncio.sleep(START_DELAY_SECONDS)
        while True:
            try:
                await self.tick()
            except Exception:  # eine kaputte Quelle hält den Abruf nicht für immer an
                log.exception("Marktpreise: Abruf abgebrochen")
            await asyncio.sleep(TICK.total_seconds())

    async def wanted(self) -> dict[int, set[int]]:
        """Je Server (Spiel-Nummer) die handelbaren Gegenstände aus allen gemeldeten Inventaren."""
        from .inventory import Inventory  # hier, weil inventory.py dieses Modul für die Preise lädt

        async with self.sessionmaker() as db:
            rows = (await db.execute(select(Inventory.server_id, Inventory.stacks)
                                     .where(Inventory.server_id.is_not(None)))).all()
            ids = {s["item_id"] for _, stacks in rows for s in stacks}
            names = dict((await db.execute(select(Item.id, Item.name_en).where(Item.id.in_(ids)))).all()) if ids else {}
        out: dict[int, set[int]] = {}
        for server_id, stacks in rows:
            # unbekannte Gegenstände (noch nicht in `items`) dürfen mit: aion2.exchange kennt sie vielleicht
            out.setdefault(server_id, set()).update(s["item_id"] for s in stacks if tradable(names.get(s["item_id"])))
        return {k: v for k, v in out.items() if v}

    async def servers(self) -> dict[int, tuple[int, str]]:
        """Spiel-Nummer → (Nummer bei aion2.exchange, Name); leer bei jedem Fehler."""
        try:
            r = await self.http.get(f"{BASE}/servers", headers=HEADERS, timeout=TIMEOUT)
            r.raise_for_status()
            out = {}
            for s in r.json()["servers"]:
                if isinstance(s.get("game_server_key"), int) and isinstance(s.get("server_id"), int):
                    out[s["game_server_key"]] = (s["server_id"], str(s.get("name") or "")[:40] or None)
            return out
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            log.info("Marktpreise: Serverliste nicht lesbar")
            return {}

    async def items(self, server: int, keys: list[int]) -> dict[int, dict] | None:
        """Einträge von /api/items je Gegenstand; None bei jedem Fehler."""
        try:
            r = await self.http.get(f"{BASE}/items", headers=HEADERS, timeout=TIMEOUT,
                                    params={"keys": ",".join(map(str, keys)), "server": server, "limit": CHUNK})
            r.raise_for_status()
            return {row["item_key"]: row for row in r.json()["items"]
                    if isinstance(row, dict) and isinstance(row.get("item_key"), int)}
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            log.info("Marktpreise: Server %s nicht lesbar", server)
            return None

    async def tick(self) -> int:
        """Ein Abruf; gibt die Zahl der gespeicherten Preise zurück (0: nichts zu tun oder nicht erreichbar)."""
        wanted = await self.wanted()
        if not wanted:
            return 0
        servers = await self.servers()
        stored, first = 0, True
        for game_server, ids in sorted(wanted.items()):
            if game_server not in servers:
                continue
            exchange_id, name = servers[game_server]
            ordered = sorted(ids)
            for i in range(0, len(ordered), CHUNK):
                if not first:
                    await asyncio.sleep(self.pause)
                first = False
                keys = ordered[i:i + CHUNK]
                got = await self.items(exchange_id, keys)
                if got is not None:
                    stored += await self._store(game_server, name, keys, got)
        return stored

    async def _store(self, server_id: int, name: str | None, keys: list[int], got: dict[int, dict]) -> int:
        now = datetime.now(UTC)
        async with self.sessionmaker() as db:
            existing = {p.item_id: p for p in (await db.scalars(
                select(MarketPrice).where(MarketPrice.server_id == server_id, MarketPrice.item_id.in_(keys)))).all()}
            for item_id in keys:
                price, listings = _price(got[item_id]) if item_id in got else (None, 0)
                row = existing.get(item_id)
                if row is None:
                    row = MarketPrice(server_id=server_id, item_id=item_id)
                    db.add(row)
                row.price, row.listings, row.server_name, row.fetched_at = price, listings, name, now
            await db.commit()
        return len(keys)
