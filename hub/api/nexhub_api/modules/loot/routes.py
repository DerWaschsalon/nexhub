"""Beute: Dropraten je Boss aus der Würfel-Beute der hochgeladenen Runs (loot.py), nur mit Login.

    GET /api/loot   Dungeons mit ihren Bossen und Gegenständen

Gerechnet wird beim Aufruf aus den Zusammenfassungen der Runs; es sind wenige hundert Zeilen.
"""
from __future__ import annotations

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel
from sqlalchemy import select

from ...deps import DB, CurrentUser
from ..logs.models import Run
from ..logs.routes import dungeon_info, dungeon_names
from .dedupe import KillRow, RunRow, unique_kills
from .items import Item as ItemRow
from .table import MIN_KILLS, personal_table, table

router = APIRouter(prefix="/api/loot", tags=["runs"])


class Item(BaseModel):
    item_id: int
    name: str | None  # englischer Name aus der Gegenstandsdatenbank, None: noch nicht abgeglichen
    icon: str | None
    grade: str | None
    drops: int  # Siege, bei denen der Gegenstand zum Würfeln stand (personal: Spieler, die ihn bekamen)
    kills: int  # Würfel: Siege; persönlich: Spieler-Siege
    one_in: float | None  # None: zu wenig Siege für eine Rate
    one_in_low: float | None
    one_in_high: float | None


class Boss(BaseModel):
    mob: int
    name: str
    kills: int
    player_kills: int  # Nenner der persönlichen Raten: Spieler mal Siege (Aufnahmen mit Drops)
    items: list[Item]  # Würfel-Beute
    personal: list[Item]  # persönliche Drops


class Dungeon(BaseModel):
    dungeon_id: int
    dungeon: str
    difficulty: str | None
    runs: int  # Runs, deren Aufnahme Beute oder Drops meldet
    bosses: list[Boss]


class Loot(BaseModel):
    min_kills: int
    dungeons: list[Dungeon]


class PlayerDrops(BaseModel):
    name: str
    drops: int


class PlayerDrop(BaseModel):
    t_ms: int  # Ende des Kampfes
    dungeon: str
    boss: str
    item_id: int
    count: int
    name: str | None
    icon: str | None
    grade: str | None


async def item_rows(db, ids: set[int]) -> dict[int, ItemRow]:
    if not ids:
        return {}
    return {i.id: i for i in (await db.scalars(select(ItemRow).where(ItemRow.id.in_(ids)))).all()}


def item_out(item_id: int, rows: dict[int, ItemRow], **rest) -> Item:
    row = rows.get(item_id)
    return Item(item_id=item_id, name=row and row.name_en, icon=row and row.icon, grade=row and row.grade, **rest)


async def load_runs(db) -> list[RunRow]:
    rows = (await db.execute(select(Run.id, Run.dungeon_id, Run.dungeon, Run.difficulty, Run.summary)
                             .order_by(Run.start_ms))).all()
    return [RunRow(r.id, r.dungeon_id, r.dungeon, r.difficulty, r.summary) for r in rows]


@router.get("")
async def loot(request: Request, user: CurrentUser, db: DB) -> Loot:
    runs = await load_runs(db)
    by_dungeon: dict[int, list[RunRow]] = {}
    for run in runs:
        if run.summary.get("loot_tracked") or run.summary.get("drops_tracked"):
            by_dungeon.setdefault(run.dungeon_id, []).append(run)
    personal: dict[int, dict[int, dict]] = {}
    for dungeon_id, d_runs in by_dungeon.items():
        personal[dungeon_id] = personal_table(unique_kills(d_runs))
    rolls = {dungeon_id: {b["mob"]: b for b in table([r.summary for r in d_runs])}
             for dungeon_id, d_runs in by_dungeon.items()}
    ids = {i["item_id"] for d in rolls.values() for b in d.values() for i in b["items"]}
    ids |= {i["item_id"] for d in personal.values() for b in d.values() for i in b["items"]}
    rows = await item_rows(db, ids)
    info = dungeon_info(request)
    dungeons = []
    for dungeon_id, d_runs in by_dungeon.items():
        # Name wie auf der Runs-Seite: Abyss Logs, sonst die eigene Tabelle statt „Dungeon <ID>“
        name, difficulty = dungeon_names(dungeon_id, d_runs[-1].dungeon, d_runs[-1].difficulty, info)
        bosses = []
        for mob in {**rolls[dungeon_id], **personal[dungeon_id]}:
            roll, own = rolls[dungeon_id].get(mob), personal[dungeon_id].get(mob)
            src = roll or own
            bosses.append(Boss(
                mob=mob, name=src["name"], kills=src["kills"], player_kills=own["player_kills"] if own else 0,
                items=[item_out(**i, rows=rows) for i in (roll["items"] if roll else [])],
                personal=[item_out(**i, rows=rows) for i in (own["items"] if own else [])]))
        dungeons.append(Dungeon(dungeon_id=dungeon_id, dungeon=name, difficulty=difficulty, runs=len(d_runs),
                                bosses=bosses))
    return Loot(min_kills=MIN_KILLS, dungeons=sorted(dungeons, key=lambda d: d.dungeon))


def all_kills(runs: list[RunRow]) -> list[KillRow]:
    by_dungeon: dict[int, list[RunRow]] = {}
    for run in runs:
        by_dungeon.setdefault(run.dungeon_id, []).append(run)
    return [k for d_runs in by_dungeon.values() for k in unique_kills(d_runs)]


@router.get("/players")
async def players(user: CurrentUser, db: DB) -> list[PlayerDrops]:
    """Spieler mit mindestens einem Drop, die meisten zuerst (je Kill einmal gezählt)."""
    totals: dict[str, int] = {}
    for k in all_kills(await load_runs(db)):
        for owner, _ in {(d["owner"], d["item_id"]) for d in k.drops}:
            totals[owner] = totals.get(owner, 0) + 1
    return [PlayerDrops(name=n, drops=c) for n, c in sorted(totals.items(), key=lambda t: (-t[1], t[0]))]


@router.get("/players/{name}")
async def player_drops(request: Request, name: str, user: CurrentUser, db: DB,
                       before_ms: int | None = None, limit: int = Query(50, ge=1, le=200)) -> list[PlayerDrop]:
    """Die Drops eines Spielers, neueste zuerst; `before_ms` blättert (nur Kämpfe, die davor endeten)."""
    runs = await load_runs(db)
    meta = {r.run_id: r for r in runs}
    seen: set[tuple[int, int, int]] = set()
    found: list[tuple[KillRow, dict]] = []
    for k in all_kills(runs):
        if before_ms is not None and k.end_ms >= before_ms:
            continue
        for d in k.drops:
            if d["owner"] == name and (k.run_id, k.mob, k.end_ms, d["item_id"]) not in seen:
                seen.add((k.run_id, k.mob, k.end_ms, d["item_id"]))
                found.append((k, d))
    found.sort(key=lambda t: (-t[0].end_ms, t[1]["item_id"]))
    if len(found) > limit:  # nie mitten in einem Kill teilen, sonst fehlen die Rest-Drops auf der nächsten Seite
        last = found[limit - 1][0].end_ms
        while limit < len(found) and found[limit][0].end_ms == last:
            limit += 1
        found = found[:limit]
    rows = await item_rows(db, {d["item_id"] for _, d in found})
    info = dungeon_info(request)
    out = []
    for k, d in found:
        run = meta[k.run_id]
        dungeon, _ = dungeon_names(run.dungeon_id, run.dungeon, run.difficulty, info)
        row = rows.get(d["item_id"])
        out.append(PlayerDrop(t_ms=k.end_ms, dungeon=dungeon, boss=k.name, item_id=d["item_id"], count=d["count"],
                              name=row and row.name_en, icon=row and row.icon, grade=row and row.grade))
    return out
