from datetime import UTC, datetime

from nexhub_api.modules.loot.inventory import merged
from nexhub_api.modules.loot.items import Item

from .conftest import ADMIN, MEMBER
from .test_devices import bearer, pair
from .test_parses import db_do

BAG = [{"item_id": 1, "count": 3, "place": "bag", "expires_ms": None},
       {"item_id": 1, "count": 2, "place": "bag", "expires_ms": 2000},
       {"item_id": 1, "count": 5, "place": "warehouse", "expires_ms": None},
       {"item_id": 2, "count": 1, "place": "bag", "expires_ms": 1000}]


def put(client, token, name="Navonex", stacks=BAG):
    return client.put("/api/inventory/device", json={"name": name, "server_id": 2302, "stacks": stacks},
                      headers=bearer(token))


def add_item(database_url):
    async def work(sm):
        async with sm() as db:
            db.add(Item(id=1, name_en="Odyle Energy", name_de=None, icon="https://cdn/1.png", grade="Rare",
                        category="Consumable", fetched_at=datetime.now(UTC)))
            await db.commit()
    db_do(database_url, work)


def test_zusammenzaehlen_je_ort():
    assert merged(BAG) == {(1, "bag"): {"count": 5, "expires_ms": 2000},
                           (1, "warehouse"): {"count": 5, "expires_ms": None},
                           (2, "bag"): {"count": 1, "expires_ms": 1000}}


def test_nexboard_meldet_und_nur_das_konto_sieht_es(client, as_user, database_url):
    add_item(database_url)
    member = as_user(MEMBER)
    token = pair(client, member)
    assert put(client, token).status_code == 204
    [char] = member.get("/api/inventory").json()
    assert char["name"] == "Navonex" and char["server_id"] == 2302 and char["updated_at"]
    rows = [(i["item_id"], i["place"], i["count"], i["expires_ms"], i["name"]) for i in char["items"]]
    assert rows == [(1, "bag", 5, 2000, "Odyle Energy"), (2, "bag", 1, 1000, None),
                    (1, "warehouse", 5, None, "Odyle Energy")]
    # ein neuer Stand ersetzt den alten, ein zweiter Charakter kommt dazu
    assert put(client, token, stacks=BAG[:1]).status_code == 204
    assert put(client, token, name="Gamunex", stacks=[]).status_code == 204
    chars = {c["name"]: c for c in member.get("/api/inventory").json()}
    assert set(chars) == {"Navonex", "Gamunex"} and len(chars["Navonex"]["items"]) == 1
    assert as_user(ADMIN).get("/api/inventory").json() == []  # fremde Konten sehen nichts
    assert client.get("/api/inventory").status_code == 401


def test_nur_mit_geraete_token_und_gueltigen_stapeln(client, as_user):
    assert put(client, "falsch").status_code == 401
    token = pair(client, as_user(MEMBER))
    assert put(client, token, stacks=[{"item_id": 1, "count": 0, "place": "bag"}]).status_code == 422
    assert put(client, token, stacks=[{"item_id": 1, "count": 1, "place": "legion"}]).status_code == 422
    assert put(client, token, name="").status_code == 422
