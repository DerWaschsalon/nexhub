"""Gegenstandsdaten (Name, Symbol, Seltenheit, Art) aus dem offiziellen Gegenstandsverzeichnis von NCSOFT.

Die Suche der API ignoriert `keyword` (auch Nummern), liefert also nur die Liste seitenweise (50 je Seite, die
ersten 10.000 Einträge). Der Abruf blättert deshalb durch die Seiten, bis alle fehlenden Nummern gefunden sind.
Nie im Anfragepfad: nur der Hintergrundabruf (ItemFetcher.run) ruft die API auf. Fehler lassen die Nummer ohne
Zeile; sie kommt beim nächsten Durchlauf wieder dran. Eine Nummer, die nicht in der Liste stand, wird bis zum
Neustart nicht erneut gesucht.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime

import httpx
from sqlalchemy import BigInteger, DateTime, String, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from ...models import Base
from ..logs.models import Run

log = logging.getLogger(__name__)

URL = "https://api-goats.plaync.com/aion2/v2.0/dict/search/item"
GRADE_ORDER = ("Common", "Rare", "Legend", "Unique", "Epic")  # API-Kennung; Anzeige: Epic = Legend, Heroic = Epic
TICK_SECONDS = 24 * 3600
TIMEOUT = 10.0
PER_RUN = 50
PAGE_SIZE = 50
MAX_PAGES = 200  # die API liefert nur die ersten 10.000 Einträge
PAUSE_SECONDS = 0.5


class Item(Base):
    __tablename__ = "items"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)  # Gegenstands-ID
    name_de: Mapped[str | None] = mapped_column(String(200))
    name_en: Mapped[str] = mapped_column(String(200))
    icon: Mapped[str] = mapped_column(String(300))
    grade: Mapped[str] = mapped_column(String(20))
    category: Mapped[str | None] = mapped_column(String(80))
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def item_ids(summary: dict) -> set[int]:
    ids: set[int] = set()
    for boss in summary.get("bosses") or []:
        for key in ("loot", "drops"):
            for entry in boss.get(key) or []:
                if isinstance(entry, dict) and isinstance(entry.get("item_id"), int):
                    ids.add(entry["item_id"])
    return ids


async def missing_items(db: AsyncSession) -> set[int]:
    """Gegenstands-IDs aus Drops und Würfel-Beute aller Runs ohne Eintrag in `items`."""
    wanted: set[int] = set()
    for summary in (await db.scalars(select(Run.summary))).all():
        wanted |= item_ids(summary or {})
    if not wanted:
        return set()
    known = set((await db.scalars(select(Item.id).where(Item.id.in_(wanted)))).all())
    return wanted - known


async def _page(http: httpx.AsyncClient, locale: str, page: int) -> tuple[list[dict], int] | None:
    """Eine Seite des Verzeichnisses (Einträge, letzte Seite); None bei jedem Fehler."""
    try:
        r = await http.get(URL, params={"size": PAGE_SIZE, "page": page, "locale": locale}, timeout=TIMEOUT)
        r.raise_for_status()
        data = r.json()
        contents = data["contents"]
        last = int(data["pagination"]["lastPage"])
        if not isinstance(contents, list):
            return None
        return [c for c in contents if isinstance(c, dict)], last
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        log.info("Gegenstände: Seite %s (%s) nicht lesbar", page, locale)
        return None


def _text(value: object, limit: int) -> str | None:
    return value.strip()[:limit] if isinstance(value, str) and value.strip() else None


class ItemFetcher:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], http: httpx.AsyncClient,
                 pause: float = PAUSE_SECONDS) -> None:
        self.sessionmaker, self.http, self.pause = sessionmaker, http, pause
        self.not_found: set[int] = set()  # nur im Speicher

    async def run(self) -> None:
        """Läuft, bis der Hub beendet wird: beim Start und danach alle 24 Stunden."""
        while True:
            started = time.monotonic()
            try:
                await self.tick()
            except Exception:  # eine kaputte Quelle hält den Abruf nicht für immer an
                log.exception("Gegenstände: Durchlauf abgebrochen")
            await asyncio.sleep(max(0.0, TICK_SECONDS - (time.monotonic() - started)))

    async def tick(self) -> int:
        """Ein Durchlauf; gibt zurück, wie viele Gegenstände neu gespeichert wurden."""
        async with self.sessionmaker() as db:
            wanted = sorted(await missing_items(db) - self.not_found)[:PER_RUN]
        if not wanted:
            return 0
        found = await self._scan(set(wanted))
        if found is None:
            return 0  # Quelle gestört
        now = datetime.now(UTC)
        async with self.sessionmaker() as db:
            for item_id, row in found.items():
                db.add(Item(id=item_id, fetched_at=now, **row))
            await db.commit()
        self.not_found |= set(wanted) - found.keys()
        return len(found)

    async def _scan(self, wanted: set[int]) -> dict[int, dict] | None:
        """Blättert durch en-US, bis alle gefunden sind; holt dann zu den Seiten mit Treffern de-DE nach."""
        found: dict[int, dict] = {}
        pages: dict[int, int] = {}
        page, last = 1, MAX_PAGES
        while page <= min(last, MAX_PAGES) and len(found) < len(wanted):
            if page > 1:
                await asyncio.sleep(self.pause)
            got = await _page(self.http, "en-US", page)
            if got is None:
                return None  # Quelle gestört: nichts speichern, nächster Durchlauf
            contents, last = got
            for c in contents:
                row = self._row(c)
                if row and c["id"] in wanted:
                    found[c["id"]] = row
                    pages[c["id"]] = page
            page += 1
        for p in sorted(set(pages.values())):
            await asyncio.sleep(self.pause)
            got = await _page(self.http, "de-DE", p)
            if got is None:
                continue
            for c in got[0]:
                if c.get("id") in found and (name := _text(c.get("name"), 200)):
                    found[c["id"]]["name_de"] = name
        return found

    @staticmethod
    def _row(c: dict) -> dict | None:
        name, icon, grade = _text(c.get("name"), 200), _text(c.get("image"), 300), _text(c.get("grade"), 20)
        if not isinstance(c.get("id"), int) or not (name and icon and grade):
            return None
        return {"name_en": name, "name_de": None, "icon": icon, "grade": grade,
                "category": _text(c.get("categoryName"), 80)}
