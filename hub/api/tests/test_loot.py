"""Beute: Zuordnung zum Boss beim Hochladen, Dropraten mit Band (loot.py), Seite nur mit Login."""
from datetime import UTC, datetime

from nexhub_api.modules.loot import table as loot
from nexhub_api.modules.loot.dedupe import RunRow, unique_kills
from nexhub_api.modules.loot.items import Item
from nexhub_api.modules.loot.table import MIN_KILLS

from .conftest import ADMIN, MEMBER
from .test_devices import pair
from .test_parses import add_run, db_do
from .test_runs import nexlog, upload

BOSS_1_END = 1_792_000_000_000 + 300_000 + 100_000  # Boss 1 aus test_runs.fight(): Start plus Dauer


def summary(kills_with: int, kills_without: int, tracked: bool = True) -> list[dict]:
    """So viele Siege über „Boss“, davon `kills_with` mit dem Gegenstand 7."""
    boss = {"mob": 1, "name": "Boss", "killed": True}
    runs = [{"loot_tracked": tracked, "bosses": [{**boss, "loot": [{"item_id": 7, "count": 1}]}]}] * kills_with
    return runs + [{"loot_tracked": tracked, "bosses": [{**boss, "loot": []}]}] * kills_without


def test_rate_mit_band():
    item = loot.table(summary(10, 30))[0]["items"][0]
    assert (item["drops"], item["kills"], item["one_in"]) == (10, 40, 4.0)
    assert item["one_in_low"] < 4.0 < item["one_in_high"]
    low, high = loot.wilson(10, 40)
    assert round(low, 3) == 0.156 and round(high, 3) == 0.376  # von Hand nachgerechnet, 90 %


def test_zu_wenige_siege_nur_zaehlung():
    item = loot.table(summary(2, MIN_KILLS - 3))[0]["items"][0]
    assert item["drops"] == 2 and item["one_in"] is None


def test_nur_runs_die_beute_melden_und_nur_siege():
    assert loot.table(summary(5, 5, tracked=False)) == []
    wipe = [{"loot_tracked": True, "bosses": [{"mob": 1, "name": "Boss", "killed": False, "loot": []}]}]
    assert loot.table(wipe) == []


def test_zweimal_derselbe_gegenstand_zaehlt_als_ein_sieg():
    double = [{"loot_tracked": True, "bosses": [{"mob": 1, "name": "Boss", "killed": True,
                                                 "loot": [{"item_id": 7, "count": 1}, {"item_id": 7, "count": 2}]}]}]
    assert loot.count(double)[0].drops == {7: 1}


def test_hochladen_ordnet_beute_dem_boss_zu(client, as_user):
    admin = as_user(ADMIN)
    token = pair(client, admin)
    drops = [{"t_ms": BOSS_1_END + 5_000, "item_id": 110430050, "count": 1},  # nach Boss 1 (besiegt)
             {"t_ms": BOSS_1_END - 200_000, "item_id": 9, "count": 1}]  # vor dem ersten Sieg: Gegner auf dem Weg
    run_id = upload(client, token, nexlog(loot=drops)).json()["id"]
    bosses = admin.get(f"/api/runs/{run_id}").json()["summary"]["bosses"]
    assert bosses[0]["loot"] == [{"item_id": 110430050, "count": 1}] and bosses[1]["loot"] == []

    page = as_user(MEMBER).get("/api/loot").json()
    assert page["min_kills"] == MIN_KILLS and len(page["dungeons"]) == 1
    dungeon = page["dungeons"][0]
    assert (dungeon["dungeon"], dungeon["runs"]) == ("Ferocious Horn Den", 1)
    assert dungeon["bosses"][0]["kills"] == 1 and dungeon["bosses"][0]["items"][0]["item_id"] == 110430050
    assert client.get("/api/loot").status_code == 401


def test_runs_ohne_beute_meldung_fehlen(client, as_user):
    admin = as_user(ADMIN)
    upload(client, pair(client, admin), nexlog())  # ältere NexBoard: das Feld fehlt
    assert admin.get("/api/loot").json()["dungeons"] == []


def test_dungeon_ohne_namen_bekommt_den_aus_der_tabelle(client, as_user):
    """Die Aufnahme kennt manche IDs nicht („Dungeon 600082“): die Seite zeigt den Namen wie die Runs-Seite."""
    admin = as_user(ADMIN)
    drops = [{"t_ms": BOSS_1_END + 5_000, "item_id": 110430050, "count": 1}]
    upload(client, pair(client, admin), nexlog(loot=drops, dungeon_id=600082, dungeon="Dungeon 600082"))
    [dungeon] = as_user(MEMBER).get("/api/loot").json()["dungeons"]
    assert (dungeon["dungeon_id"], dungeon["dungeon"]) == (600082, "Abyssal Forge: Ludra")


BOSS_1_START = 1_792_000_000_000 + 300_000
BOSS_1_MOB = 2_400_001


def drop(t_ms: int, mob: int = BOSS_1_MOB, item_id: int = 7) -> dict:
    return {"t_ms": t_ms, "mob": mob, "item_id": item_id, "count": 1, "owner": "Testheld"}


def run_bosses(client, as_user, drops):
    admin = as_user(ADMIN)
    run_id = upload(client, pair(client, admin), nexlog(drops=drops)).json()["id"]
    return admin.get(f"/api/runs/{run_id}").json()["summary"]


def test_drop_gehoert_zum_boss_mit_gleicher_monster_id(client, as_user):
    summary = run_bosses(client, as_user, [drop(BOSS_1_START + 50_000), drop(BOSS_1_START + 50_000, mob=99, item_id=8)])
    assert summary["drops_tracked"] is True
    assert summary["bosses"][0]["drops"] == [{"item_id": 7, "count": 1, "owner": "Testheld"}]
    assert summary["bosses"][1]["drops"] == []


def test_drop_ausserhalb_des_fensters_zaehlt_nicht(client, as_user):
    summary = run_bosses(client, as_user, [drop(BOSS_1_END + 70_000), drop(BOSS_1_START - 5_000)])
    assert [b["drops"] for b in summary["bosses"]] == [[], []]


def test_ohne_drops_feld_nicht_mitgeschrieben(client, as_user):
    summary = run_bosses(client, as_user, None)
    assert summary["drops_tracked"] is False


HOUR = 3_600_000
T0 = 1_792_000_000_000


def kill(start: int, drops: list[tuple[str, int]], mob: int = 5, players: tuple[str, ...] = ("Navonex",)) -> dict:
    return {"mob": mob, "name": "Boss", "start_ms": start, "duration_ms": 60_000, "killed": True,
            "players": [{"name": n, "cls": None} for n in players], "loot": [],
            "drops": [{"item_id": i, "count": 1, "owner": o} for o, i in drops]}


def run_summary(*bosses: dict, party: int = 0) -> dict:
    players = [{"name": f"P{i}", "cls": None} for i in range(party)]
    return {"loot_tracked": False, "drops_tracked": True, "players": players, "bosses": list(bosses)}


def add_runs(database_url, *summaries: dict) -> None:
    async def work(sm):
        for i, s in enumerate(summaries):
            await add_run(sm, s, start_ms=s["bosses"][0]["start_ms"] + i)
    db_do(database_url, work)


def test_persoenliche_rate_je_boss(client, as_user, database_url):
    """4 Siege mal 5 Spieler = 20 Spieler-Siege, zwei Besitzer bekamen den Gegenstand: 1 zu 10."""
    kills = [kill(T0 + n * HOUR, [("A", 9), ("B", 9)] if n == 0 else [], players=("A", "B", "C", "D", "E"))
             for n in range(4)]
    add_runs(database_url, *[run_summary(k, party=5) for k in kills])
    [boss] = as_user(MEMBER).get("/api/loot").json()["dungeons"][0]["bosses"]
    [item] = boss["personal"]
    assert boss["player_kills"] == 20
    assert (item["item_id"], item["drops"], item["kills"], item["one_in"]) == (9, 2, 20, 10.0)


def test_unique_kills_direkt():
    def row(run_id, end, players=("A",), mob=5, drops=()):
        b = {"mob": mob, "name": "B", "start_ms": end - 1000, "duration_ms": 1000, "killed": True,
             "players": [{"name": n} for n in players], "drops": [{"item_id": i, "owner": "A"} for i in drops]}
        return RunRow(run_id, 1, "D", None, {"drops_tracked": True, "players": [], "bosses": [b]})

    one = unique_kills([row(1, 100_000, drops=[1]), row(2, 110_000, drops=[1, 2])])
    assert [(k.run_id, len(k.drops)) for k in one] == [(2, 2)]
    assert len(unique_kills([row(1, 100_000), row(2, 131_000)])) == 2
    assert len(unique_kills([row(1, 100_000), row(2, 100_000, players=("Z",))])) == 2


def test_doppelter_upload_zaehlt_einmal(client, as_user, database_url):
    add_runs(database_url,
             run_summary(kill(T0, [("Navonex", 1), ("Navonex", 2)], players=("Navonex", "Morgan"))),
             run_summary(kill(T0 + 10_000, [("Navonex", 1)], players=("Navonex", "Morgan"))))
    [boss] = as_user(MEMBER).get("/api/loot").json()["dungeons"][0]["bosses"]
    assert boss["kills"] == 1
    assert sorted((i["item_id"], i["drops"]) for i in boss["personal"]) == [(1, 1), (2, 1)]


def test_spieler_liste_und_drops(client, as_user, database_url):
    add_runs(database_url,
             run_summary(kill(T0, [("Navonex", 1), ("Morgan", 2)], players=("Navonex", "Morgan"))),
             run_summary(kill(T0 + HOUR, [("Navonex", 3)])))
    member = as_user(MEMBER)
    assert member.get("/api/loot/players").json() == [{"name": "Navonex", "drops": 2}, {"name": "Morgan", "drops": 1}]
    rows = member.get("/api/loot/players/Navonex").json()
    assert [(r["item_id"], r["boss"], r["t_ms"]) for r in rows] == [(3, "Boss", T0 + HOUR + 60_000),
                                                                    (1, "Boss", T0 + 60_000)]
    assert rows[0]["dungeon"] and rows[0]["name"] is None
    older = member.get(f"/api/loot/players/Navonex?before_ms={T0 + HOUR}").json()
    assert [r["item_id"] for r in older] == [1]


def test_spieler_drops_nur_angemeldet(client, as_user, database_url):
    add_runs(database_url, run_summary(kill(T0, [("Navonex", 1)])))
    assert client.get("/api/loot/players").status_code == 401
    assert client.get("/api/loot/players/Navonex").status_code == 401
    assert as_user(MEMBER).get("/api/loot/players/Navonex").status_code == 200


def test_gegenstand_mit_namen(client, as_user, database_url):
    async def work(sm):
        async with sm() as db:
            db.add(Item(id=1, name_en="Sword", name_de=None, icon="https://cdn/1.png", grade="Epic",
                        category="Weapon", fetched_at=datetime.now(UTC)))
            await db.commit()
    db_do(database_url, work)
    add_runs(database_url, run_summary(kill(T0, [("Navonex", 1), ("Navonex", 2)])))
    [boss] = as_user(MEMBER).get("/api/loot").json()["dungeons"][0]["bosses"]
    by_id = {i["item_id"]: i for i in boss["personal"]}
    assert (by_id[1]["name"], by_id[1]["icon"], by_id[1]["grade"]) == ("Sword", "https://cdn/1.png", "Epic")
    assert (by_id[2]["name"], by_id[2]["icon"], by_id[2]["grade"]) == (None, None, None)


def test_spieler_drops_seitenweise_ohne_luecken(client, as_user, database_url):
    add_runs(database_url, run_summary(kill(T0, [("Navonex", 1), ("Navonex", 2)])),
             run_summary(kill(T0 + HOUR, [("Navonex", 3)])))
    member = as_user(MEMBER)
    first = member.get("/api/loot/players/Navonex?limit=1").json()
    assert [r["item_id"] for r in first] == [3]
    second = member.get(f"/api/loot/players/Navonex?limit=1&before_ms={first[-1]['t_ms']}").json()
    assert sorted(r["item_id"] for r in second) == [1, 2]  # nie mitten im Kill geteilt
