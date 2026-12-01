"""Inventar: Tasche und persönliches Lager der eigenen Charaktere, vom gekoppelten NexBoard gemeldet.

    PUT /api/inventory/device   ganzer Stand eines Charakters (NexBoard, Geräte-Token); ersetzt den alten
    GET /api/inventory          die eigenen Charaktere mit ihren Gegenständen (Name, Symbol, Seltenheit)

Der Mitschnitt liest die Liste beim Einloggen und jede Änderung danach (A2Tools, capture/inventory.rs); der Daemon
schickt den Stand gesammelt (hub.py, INVENTORY_DELAY_S). Gespeichert wird nur der letzte Stand je Konto und Charakter,
sehen kann ihn nur das Konto selbst. Stapel desselben Gegenstands am selben Ort werden beim Lesen zusammengezählt.
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field
from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, UniqueConstraint, select
from sqlalchemy.orm import Mapped, mapped_column

from ...db import aware
from ...deps import DB, CurrentDevice, CurrentUser
from ...models import Base, BigID
from .items import Item as ItemRow

router = APIRouter(prefix="/api/inventory", tags=["runs"])

MAX_STACKS = 2000  # wie der Daemon (INVENTORY_MAX_STACKS)
Place = Literal["bag", "warehouse"]


class Inventory(Base):
    """Letzter gemeldeter Stand von Tasche und Lager eines Charakters (stacks: Liste von StackIn als dict)."""

    __tablename__ = "inventories"
    __table_args__ = (UniqueConstraint("user_id", "name"),)

    id: Mapped[int] = mapped_column(BigID, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(64))
    server_id: Mapped[int | None] = mapped_column(Integer)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    stacks: Mapped[list] = mapped_column(JSON)


class StackIn(BaseModel):
    item_id: int = Field(ge=0)
    count: int = Field(ge=1)
    place: Place
    expires_ms: int | None = None  # nur bei Gegenständen, die ablaufen


class InventoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    server_id: int | None = None
    stacks: list[StackIn] = Field(max_length=MAX_STACKS)


class InventoryItem(BaseModel):
    item_id: int
    count: int  # alle Stapel am selben Ort zusammen
    place: Place
    expires_ms: int | None  # das früheste Ende der Stapel
    name: str | None  # englischer Name aus der Gegenstandsdatenbank, None: dort unbekannt
    icon: str | None
    grade: str | None
    category: str | None


class CharacterInventory(BaseModel):
    name: str
    server_id: int | None
    updated_at: datetime
    items: list[InventoryItem]


@router.put("/device", status_code=204)
async def put_inventory(body: InventoryIn, device: CurrentDevice, db: DB) -> Response:
    name = body.name.strip()
    row = await db.scalar(select(Inventory).where(Inventory.user_id == device.user_id, Inventory.name == name))
    if row is None:
        row = Inventory(user_id=device.user_id, name=name)
        db.add(row)
    row.server_id = body.server_id
    row.updated_at = datetime.now(UTC)
    row.stacks = [s.model_dump() for s in body.stacks]
    await db.commit()
    return Response(status_code=204)


def merged(stacks: list[dict]) -> dict[tuple[int, str], dict]:
    """Stapel je (Gegenstand, Ort) zusammengezählt, mit dem frühesten Ende."""
    out: dict[tuple[int, str], dict] = {}
    for s in stacks:
        key = (s["item_id"], s["place"])
        cur = out.setdefault(key, {"count": 0, "expires_ms": None})
        cur["count"] += s["count"]
        if s.get("expires_ms") is not None:
            cur["expires_ms"] = min(filter(None, (cur["expires_ms"], s["expires_ms"])))
    return out


@router.get("")
async def get_inventory(user: CurrentUser, db: DB) -> list[CharacterInventory]:
    """Die eigenen Charaktere, zuletzt gemeldeter zuerst."""
    rows = (await db.scalars(select(Inventory).where(Inventory.user_id == user.id)
                             .order_by(Inventory.updated_at.desc()))).all()
    stacks = {r.id: merged(r.stacks) for r in rows}
    ids = {item_id for m in stacks.values() for item_id, _ in m}
    items = {i.id: i for i in (await db.scalars(select(ItemRow).where(ItemRow.id.in_(ids)))).all()} if ids else {}
    out = []
    for r in rows:
        listed = []
        for (item_id, place), s in stacks[r.id].items():
            it = items.get(item_id)
            listed.append(InventoryItem(item_id=item_id, count=s["count"], place=place, expires_ms=s["expires_ms"],
                                        name=it and it.name_en, icon=it and it.icon, grade=it and it.grade,
                                        category=it and it.category))
        listed.sort(key=lambda i: (i.place, i.name is None, i.name or "", i.item_id))
        out.append(CharacterInventory(name=r.name, server_id=r.server_id, updated_at=aware(r.updated_at),
                                      items=listed))
    return out
