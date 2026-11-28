"""Gegenstandsdaten: täglicher Vollabgleich des offiziellen Verzeichnisses (loot/items.py), mit nachgebauter API."""
import asyncio
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from nexhub_api.modules.loot.items import GRADE_ORDER, Item, ItemFetcher, missing_items

from .test_parses import add_run, boss, summary


class FakeItemApi:
    """Je Seltenheit zwei Seiten mit je zwei Gegenständen (Grade Common und Rare), sonst leer."""

    def __init__(self, fail_page: tuple[str, int] | None = None) -> None:
        self.fail_page, self.calls, self.names = fail_page, [], {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        q = dict(request.url.params)
        self.calls.append(q)
        grade, page = q["grades"], int(q["page"])
        assert q["locale"] == "en-US"
        if self.fail_page == (grade, page):
            return httpx.Response(500, text="boom")
        base = {"Common": 1000, "Rare": 2000}.get(grade)
        if base is None:
            return httpx.Response(200, json={"contents": [], "pagination": {"page": page, "lastPage": 1, "total": 0}})
        ids = [base + (page - 1) * 2 + i for i in (1, 2)]
        contents = [{"id": i, "name": self.names.get(i, f"Item {i}"), "image": f"https://cdn/{i}.png",
                     "grade": grade, "categoryName": "Cat"} for i in ids]
        return httpx.Response(200, json={"contents": contents,
                                         "pagination": {"page": page, "lastPage": 2, "total": 4}})


def with_fetcher(database_url, api, work):
    async def go():
        engine = create_async_engine(database_url)
        sm = async_sessionmaker(engine, expire_on_commit=False)
        async with httpx.AsyncClient(transport=httpx.MockTransport(api)) as http:
            result = await work(ItemFetcher(sm, http, pause=0), sm)
        await engine.dispose()
        return result
    return asyncio.run(go())


async def rows(sm) -> list[Item]:
    async with sm() as db:
        return list((await db.scalars(select(Item).order_by(Item.id))).all())


async def age(sm, hours: int) -> None:
    async with sm() as db:
        await db.execute(update(Item).values(fetched_at=datetime.now(UTC) - timedelta(hours=hours)))
        await db.commit()


def test_vollabgleich_speichert_alle_seiten(database_url):
    api = FakeItemApi()

    async def work(fetcher, sm):
        assert await fetcher.tick() == 8
        return await rows(sm)
    got = with_fetcher(database_url, api, work)
    assert [r.id for r in got] == [1001, 1002, 1003, 1004, 2001, 2002, 2003, 2004]
    r = got[0]
    assert (r.name_en, r.name_de, r.grade, r.category, r.icon) == ("Item 1001", None, "Common", "Cat", "https://cdn/1001.png")
    assert {c["grades"] for c in api.calls} == set(GRADE_ORDER)
    assert all(c["size"] == "50" for c in api.calls)


def test_fehlerseite_laesst_andere_seiten_stehen(database_url):
    async def work(fetcher, sm):
        assert await fetcher.tick() == 6
        return await rows(sm)
    got = with_fetcher(database_url, FakeItemApi(fail_page=("Common", 2)), work)
    assert [r.id for r in got] == [1001, 1002, 2001, 2002, 2003, 2004]


def test_zweiter_abgleich_aktualisiert_namen(database_url):
    api = FakeItemApi()

    async def work(fetcher, sm):
        await fetcher.tick()
        await age(sm, 25)
        api.names[1001] = "Renamed"
        assert await fetcher.tick() == 8
        return await rows(sm)
    got = with_fetcher(database_url, api, work)
    assert len(got) == 8 and got[0].name_en == "Renamed"


def test_abgleich_unter_24_stunden_wird_uebersprungen(database_url):
    api = FakeItemApi()

    async def work(fetcher, sm):
        await fetcher.tick()
        n = len(api.calls)
        assert await fetcher.tick() == 0
        assert len(api.calls) == n
        await age(sm, 23)
        assert await fetcher.tick() == 0
        assert len(api.calls) == n
    with_fetcher(database_url, api, work)


def test_fehlende_gegenstaende_bleiben_hilfsfunktion(database_url):
    async def work(fetcher, sm):
        b = boss(8001, [("A", "ranger", 100)])
        b["loot"] = [{"item_id": 1001, "count": 1}]
        b["drops"] = [{"item_id": 7, "count": 1, "owner": "A"}]
        await add_run(sm, summary(b))
        async with sm() as db:
            assert await missing_items(db) == {1001, 7}
        await fetcher.tick()
        async with sm() as db:
            assert await missing_items(db) == {7}
    with_fetcher(database_url, FakeItemApi(), work)
