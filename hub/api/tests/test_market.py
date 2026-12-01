"""Marktpreise von aion2.exchange (loot/market.py) mit nachgebauter API, und wie sie im Inventar erscheinen."""
import asyncio
from datetime import UTC, datetime

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from nexhub_api.modules.loot.items import Item
from nexhub_api.modules.loot.market import CHUNK, MarketFetcher, MarketPrice, tradable

from .conftest import MEMBER
from .test_devices import pair
from .test_inventory import put
from .test_parses import db_do

SERVERS = {"servers": [{"server_id": 12302, "game_server_key": 2302, "name": "Zikel"},
                       {"server_id": 11301, "game_server_key": 1301, "name": "Siel"}]}


class FakeExchange:
    """Gegenstand 1: 120 je Stück, 2: niemand bietet an, 3: gebunden, 4: kennt die Börse nicht."""

    def __init__(self, down: bool = False) -> None:
        self.down, self.calls = down, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        assert request.headers["user-agent"].startswith("NexHub")
        if self.down:
            return httpx.Response(503, json={"detail": "database unavailable"})
        if request.url.path == "/api/servers":
            return httpx.Response(200, json=SERVERS)
        q = dict(request.url.params)
        assert request.url.path == "/api/items" and q["server"] == "12302"
        rows = {1: {"item_key": 1, "price": 119.6, "listings": 7, "listed": True},
                2: {"item_key": 2, "price": None, "listings": 0, "listed": False},
                3: {"item_key": 3, "price": 5000.0, "listings": 2, "listed": True}}
        keys = [int(k) for k in q["keys"].split(",")]
        assert len(keys) <= CHUNK
        return httpx.Response(200, json={"items": [rows[k] for k in keys if k in rows]})


STACKS = [{"item_id": i, "count": c, "place": "bag", "expires_ms": None} for i, c in ((1, 10), (2, 1), (3, 4), (4, 2))]


def add_items(database_url):
    async def work(sm):
        async with sm() as db:
            for i, name in ((1, "Mithril Ore"), (2, "Rare Stone"), (3, "Event Box (Bound)")):
                db.add(Item(id=i, name_en=name, name_de=None, icon=f"https://cdn/{i}.png", grade="Rare",
                            category="Material", fetched_at=datetime.now(UTC)))
            await db.commit()
    db_do(database_url, work)


def fetch(database_url, api):
    async def go():
        engine = create_async_engine(database_url)
        sm = async_sessionmaker(engine, expire_on_commit=False)
        async with httpx.AsyncClient(transport=httpx.MockTransport(api)) as http:
            n = await MarketFetcher(sm, http, pause=0).tick()
        async with sm() as db:
            found = (await db.scalars(select(MarketPrice))).all()
            rows = {p.item_id: (p.price, p.listings, p.server_name) for p in found}
        await engine.dispose()
        return n, rows
    return asyncio.run(go())


def test_gebunden_ist_nicht_handelbar():
    assert tradable("Mithril Ore") and tradable(None)
    assert not tradable("Event Box (Bound)") and not tradable("Event Box (Bound) ")


def test_ohne_inventar_kein_abruf(database_url):
    api = FakeExchange()
    assert fetch(database_url, api) == (0, {})
    assert api.calls == []


def test_preise_im_inventar(client, as_user, database_url):
    add_items(database_url)
    member = as_user(MEMBER)
    assert put(client, pair(client, member), stacks=STACKS).status_code == 204
    [char] = member.get("/api/inventory").json()
    assert char["prices_at"] is None and all(i["unit_price"] is None for i in char["items"])

    n, rows = fetch(database_url, FakeExchange())
    # gebundene fragt der Hub nicht ab, unbekannte schon; ohne Angebot kein Preis
    assert n == 3 and rows == {1: (120, 7, "Zikel"), 2: (None, 0, "Zikel"), 4: (None, 0, "Zikel")}

    [char] = member.get("/api/inventory").json()
    assert char["market_server"] == "Zikel" and char["prices_at"]
    assert char["price_source"] == "https://aion2.exchange/"
    got = {i["item_id"]: (i["tradable"], i["unit_price"]) for i in char["items"]}
    assert got == {1: (True, 120), 2: (True, None), 3: (False, None), 4: (True, None)}


def test_boerse_weg_alte_preise_bleiben(client, as_user, database_url):
    add_items(database_url)
    member = as_user(MEMBER)
    assert put(client, pair(client, member), stacks=STACKS).status_code == 204
    assert fetch(database_url, FakeExchange())[1][1] == (120, 7, "Zikel")
    n, rows = fetch(database_url, FakeExchange(down=True))
    assert n == 0 and rows[1] == (120, 7, "Zikel")
