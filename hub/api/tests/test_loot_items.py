"""Gegenstandsdaten: Abruf aus dem offiziellen Verzeichnis (loot/items.py), mit nachgebauter API."""
import asyncio

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from nexhub_api.modules.loot.items import Item, ItemFetcher, missing_items

from .test_parses import NOW_MS, add_run, boss, summary

CATALOG = {
    110120001: ("Noble Dragon Lord Greatsword", "Edler Drachenfürst-Großschwert", "Epic", "Greatsword"),
    110120002: ("Horned Dragon Lord Greatsword", "Gehörntes Großschwert", "Legend", "Greatsword"),
    110120003: ("Other Sword", "Anderes Schwert", "Rare", "Sword"),
}


class FakeItemApi:
    def __init__(self, mode: str = "ok") -> None:
        self.mode, self.calls = mode, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        q = dict(request.url.params)
        self.calls.append(q)
        if self.mode == "500":
            return httpx.Response(500, text="boom")
        if self.mode == "json":
            return httpx.Response(200, text="<html>")
        de = q["locale"] == "de-DE"
        contents = []
        for i, (item_id, (en, de_name, grade, cat)) in enumerate(CATALOG.items()):
            c = {"id": item_id, "name": de_name if de else en, "image": f"https://cdn/{item_id}.png",
                 "grade": grade, "categoryName": cat}
            contents.append(c)
        page = int(q["page"])
        return httpx.Response(200, json={"contents": contents if page == 1 else [],
                                         "pagination": {"page": page, "lastPage": 2, "total": 3}})


def with_fetcher(database_url, api, work):
    async def go():
        engine = create_async_engine(database_url)
        sm = async_sessionmaker(engine, expire_on_commit=False)
        async with httpx.AsyncClient(transport=httpx.MockTransport(api)) as http:
            result = await work(ItemFetcher(sm, http, pause=0), sm)
        await engine.dispose()
        return result
    return asyncio.run(go())


def with_drops(*ids: int):
    b = boss(8001, [("A", "ranger", 100)])
    b["loot"] = [{"item_id": ids[0], "count": 1}]
    b["drops"] = [{"item_id": i, "count": 1, "owner": "A"} for i in ids[1:]]
    return summary(b)


async def rows(sm) -> list[Item]:
    async with sm() as db:
        return list((await db.scalars(select(Item).order_by(Item.id))).all())


def test_fehlende_gegenstaende_werden_geholt(database_url):
    async def work(fetcher, sm):
        await add_run(sm, with_drops(110120001, 110120002))
        async with sm() as db:
            assert await missing_items(db) == {110120001, 110120002}
        assert await fetcher.tick() == 2
        async with sm() as db:
            assert await missing_items(db) == set()
        return await rows(sm)
    a, b = with_fetcher(database_url, FakeItemApi(), work)
    assert (a.id, a.name_en, a.name_de, a.grade, a.category) == (
        110120001, "Noble Dragon Lord Greatsword", "Edler Drachenfürst-Großschwert", "Epic", "Greatsword")
    assert a.icon == "https://cdn/110120001.png" and a.fetched_at is not None
    assert (b.id, b.grade) == (110120002, "Legend")


def test_api_kaputt_laesst_nummer(database_url):
    for mode in ("500", "json"):
        async def work(fetcher, sm):
            await add_run(sm, with_drops(110120001))
            assert await fetcher.tick() == 0
            async with sm() as db:
                assert await missing_items(db) == {110120001}
            return await rows(sm)
        assert with_fetcher(database_url, FakeItemApi(mode), work) == []


def test_schon_bekannte_werden_nicht_neu_geholt(database_url):
    api = FakeItemApi()

    async def work(fetcher, sm):
        await add_run(sm, with_drops(110120001))
        assert await fetcher.tick() == 1
        n = len(api.calls)
        assert n > 0
        assert await fetcher.tick() == 0
        assert len(api.calls) == n
        await add_run(sm, with_drops(110120001, 110120003), start_ms=NOW_MS - 1)
        assert await fetcher.tick() == 1
        return await rows(sm)
    assert [r.id for r in with_fetcher(database_url, api, work)] == [110120001, 110120003]


def test_unbekannte_nummer_wird_nicht_dauernd_gesucht(database_url):
    api = FakeItemApi()

    async def work(fetcher, sm):
        await add_run(sm, with_drops(999))
        assert await fetcher.tick() == 0
        n = len(api.calls)
        assert await fetcher.tick() == 0
        assert len(api.calls) == n
    with_fetcher(database_url, api, work)
