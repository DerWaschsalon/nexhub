"""Gegenstandsdaten (Name, Symbol, Seltenheit, Art) aus dem offiziellen Gegenstandsverzeichnis von NCSOFT.

Die Suche der API ignoriert `keyword`, kennt aber den Filter `grades=<Seltenheit>`; je Seltenheit liegt die Zahl der
Einträge unter dem Limit von 10.000. Der Abruf gleicht deshalb täglich das ganze Verzeichnis ab (je Seltenheit
seitenweise, höchstens 50 je Seite, größere `size` wird ignoriert) und schreibt jeden Gegenstand neu oder
aktualisiert ihn. Namen gibt es nur auf Englisch (de-DE liefert keinen Namen), `name_de` bleibt leer.
Nie im Anfragepfad: nur der Hintergrundabruf (ItemFetcher.run) ruft die API auf. Ein Fehler auf einer Seite
wird protokolliert und die Seite übersprungen; bestehende Zeilen bleiben immer stehen.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import BigInteger, DateTime, String, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from ...models import Base
from ..logs.models import Run

log = logging.getLogger(__name__)

URL = "https://api-goats.plaync.com/aion2/v2.0/dict/search/item"
GRADE_ORDER = ("Common", "Rare", "Legend", "Unique", "Epic")  # API-Kennung; Anzeige: Epic = Legend, Heroic = Epic
TICK = timedelta(hours=24)
TIMEOUT = 10.0
PAGE_SIZE = 50  # mehr nimmt die API nicht an (100, 200, 500 getestet)
MAX_PAGES = 250  # Sicherung gegen eine Endlosschleife
PAUSE_SECONDS = 0.2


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


async def _page(http: httpx.AsyncClient, grade: str, page: int) -> tuple[list[dict], int] | None:
    """Eine Seite des Verzeichnisses (Einträge, letzte Seite); None bei jedem Fehler."""
    try:
        r = await http.get(URL, params={"locale": "en-US", "grades": grade, "size": PAGE_SIZE, "page": page},
                           timeout=TIMEOUT)
        r.raise_for_status()
        data = r.json()
        contents = data["contents"]
        last = int(data["pagination"]["lastPage"])
        if not isinstance(contents, list):
            return None
        return [c for c in contents if isinstance(c, dict)], last
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        log.info("Gegenstände: %s Seite %s nicht lesbar", grade, page)
        return None


def _text(value: object, limit: int) -> str | None:
    return value.strip()[:limit] if isinstance(value, str) and value.strip() else None


def _row(c: dict) -> dict | None:
    name, icon, grade = _text(c.get("name"), 200), _text(c.get("image"), 300), _text(c.get("grade"), 20)
    if not isinstance(c.get("id"), int) or not (name and icon and grade):
        return None
    return {"name_en": name, "icon": icon, "grade": grade, "category": _text(c.get("categoryName"), 80)}


class ItemFetcher:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], http: httpx.AsyncClient,
                 pause: float = PAUSE_SECONDS) -> None:
        self.sessionmaker, self.http, self.pause = sessionmaker, http, pause

    async def run(self) -> None:
        """Läuft, bis der Hub beendet wird: beim Start (falls fällig) und danach alle 24 Stunden."""
        while True:
            try:
                await self.tick()
            except Exception:  # eine kaputte Quelle hält den Abruf nicht für immer an
                log.exception("Gegenstände: Abgleich abgebrochen")
            await asyncio.sleep(TICK.total_seconds())

    async def tick(self) -> int:
        """Ein Abgleich, wenn der letzte länger als 24 Stunden her ist; gibt die Zahl der gelesenen Gegenstände
        zurück (0: übersprungen)."""
        async with self.sessionmaker() as db:
            last = await db.scalar(select(func.max(Item.fetched_at)))
        if last is not None:
            last = last if last.tzinfo else last.replace(tzinfo=UTC)
            if datetime.now(UTC) - last < TICK:
                return 0
        seen = 0
        for grade in GRADE_ORDER:
            seen += await self._sync_grade(grade)
        return seen

    async def _sync_grade(self, grade: str) -> int:
        seen, page, last = 0, 1, 1
        while page <= min(last, MAX_PAGES):
            if page > 1 or grade != GRADE_ORDER[0]:
                await asyncio.sleep(self.pause)
            got = await _page(self.http, grade, page)
            page += 1
            if got is None:
                continue  # Seite überspringen; ohne bekannte letzte Seite reicht die erste, die klappt
            contents, last = got
            seen += await self._store(contents)
        return seen

    async def _store(self, contents: list[dict]) -> int:
        rows = {c["id"]: r for c in contents if (r := _row(c))}
        if not rows:
            return 0
        now = datetime.now(UTC)
        async with self.sessionmaker() as db:
            existing = {i.id: i for i in (await db.scalars(select(Item).where(Item.id.in_(rows)))).all()}
            for item_id, row in rows.items():
                item = existing.get(item_id)
                if item is None:
                    db.add(Item(id=item_id, fetched_at=now, **row))
                else:
                    for k, v in row.items():
                        setattr(item, k, v)
                    item.fetched_at = now
            await db.commit()
        return len(rows)
