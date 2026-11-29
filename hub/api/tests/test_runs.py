"""Runs hochladen und ansehen. NexLogs aus erfundenen Daten (nexproto-Modell), nie aus echten Kampfdateien."""
from nexproto import NexLog, pack
from nexproto.nexlog import HIT_COLUMNS

from .conftest import ADMIN, BASE, MEMBER
from .test_devices import ORIGIN, bearer, pair


def fight(n: int, boss_dmg: int = 1_000_000) -> dict:
    return {
        "id": f"auto_{n}", "bossName": f"Boss {n}", "mobCode": 2400000 + n, "dungeonId": 600123,
        "startTimeMs": 1_792_000_000_000 + n * 300_000, "durationMs": 100_000, "totalDamage": boss_dmg,
        "actors": [{"actorId": 1, "nickname": "Testheld", "jobId": 14},
                   {"actorId": 2, "nickname": "Mo***n", "jobId": 17}],
        "details": {"maxHp": 1_000_000, "totalTargetDamage": boss_dmg,
                    "skills": [{"actorId": 1, "code": 1, "name": "Pfeilhagel", "dmg": boss_dmg // 2, "time": 10,
                                "crit": 4, "back": 5, "perfect": 0, "double": 1},
                               {"actorId": 1, "code": 3, "name": "Gift", "isDot": True, "dmg": boss_dmg // 4,
                                "time": 20},
                               {"actorId": 2, "code": 2, "name": "Schlag", "dmg": boss_dmg // 4, "time": 8}],
                    "deaths": [{"actorId": 2, "tsMs": 40_000, "revivedMs": 52_000}]},
    }


def nexlog(deaths: list[dict] | None = None, loot: list[dict] | None = None,
           drops: list[dict] | None = None, **run) -> bytes:
    fights = [fight(1), fight(2, boss_dmg=500_000)]
    for f in fights:
        f["dungeonId"] = run.get("dungeon_id", f["dungeonId"])
    return pack(NexLog.model_validate({
        "recorder": {"nexboard": "0.6.0"},
        "run": {"dungeon_id": 600123, "dungeon": "Ferocious Horn Den", "difficulty": "Normal",
                "start_ms": 1_792_000_300_000, "end_ms": 1_792_000_700_000, "complete": True,
                "bosses_total": 2, "bosses_killed": 1, **run},
        "you": {"name": "Testheld", "cls": "ranger"},
        "names": {"Mo***n|cleric": "Moonlin"},
        "fights": fights,
        "hits": {"auto_1": {"fight": "auto_1", "target": 1, "start_ms": 0, "columns": list(HIT_COLUMNS),
                            "flags": {"crit": 1}, "rows": [[0, 1, 0, 1, 10, 0, 1], [5, 2, 0, 2, 5, 0, 0]]}},
        "deaths": deaths or [],
        "loot": loot,  # None: die Aufnahme meldet keine Beute
        "drops": drops,  # None: die Aufnahme meldet keine persönlichen Drops
    }))


def upload(client, token, data):
    return client.post("/api/runs", content=data, headers={**bearer(token), "content-type": "application/gzip"})


def test_hochladen_und_ansehen(client, as_user):
    member = as_user(MEMBER)
    token = pair(client, member)
    data = nexlog()
    r = upload(client, token, data)
    assert r.status_code == 201, r.text
    run_id = r.json()["id"]
    assert r.json() == {"id": run_id, "url": f"{BASE}/hub/runs/{run_id}", "duplicate": False}

    runs = as_user(ADMIN).get("/api/runs").json()  # alle Angemeldeten sehen alle Runs
    assert [(x["dungeon"], x["bosses_killed"], x["fights"], x["hits"], x["character"]) for x in runs] == \
        [("Ferocious Horn Den", 1, 2, 2, "Testheld")]
    assert runs[0]["uploader"] == "Testname"
    # Namen für Suche und Filter der Liste, maskierte schon aufgelöst
    assert (runs[0]["players"], runs[0]["bosses"]) == (["Testheld", "Moonlin"], ["Boss 1", "Boss 2"])

    detail = member.get(f"/api/runs/{run_id}").json()
    s = detail["summary"]
    assert [(b["name"], b["killed"]) for b in s["bosses"]] == [("Boss 1", True), ("Boss 2", False)]
    # Maskierter Name ist über `names` aufgelöst, Schaden je Spieler über beide Bosse summiert
    assert [(p["name"], p["cls"], p["damage"]) for p in s["players"]] == \
        [("Testheld", "ranger", 1_125_000), ("Moonlin", "cleric", 375_000)]
    assert s["players"][0]["dps"] == 1_125_000 * 1000 // 200_000
    assert detail["can_delete"] is True and detail["size"] == len(data)

    # Die Datei kommt unverändert zurück
    assert member.get(f"/api/runs/{run_id}/nexlog").content == data


def test_dieselbe_datei_nur_einmal(client, as_user):
    token = pair(client, as_user(MEMBER))
    first = upload(client, token, nexlog()).json()
    again = upload(client, token, nexlog())
    assert again.status_code == 200 and again.json() == {**first, "duplicate": True}


def test_hochladen_nur_mit_geraete_token(client, as_user):
    assert upload(client, "falsch", nexlog()).status_code == 401
    member = as_user(MEMBER)
    # Auch eine Browser-Sitzung reicht nicht: hochladen dürfen nur Geräte
    assert member.post("/api/runs", content=nexlog(), headers=ORIGIN).status_code == 401


def test_kaputte_und_zu_grosse_dateien(client, as_user, monkeypatch):
    token = pair(client, as_user(MEMBER))
    r = upload(client, token, b"kein gzip")
    assert r.status_code == 422 and "gzip" in r.json()["detail"]
    import nexhub_api.modules.logs.routes as runs
    monkeypatch.setattr(runs, "MAX_PACKED", 100)
    assert upload(client, token, nexlog()).status_code == 413
    assert as_user(ADMIN).get("/api/runs").json() == []


def test_runs_nur_fuer_angemeldete(client):
    assert client.get("/api/runs").status_code == 401
    assert client.get("/api/runs/1").status_code == 401


def test_loeschen(client, as_user, tmp_path):
    member, admin = as_user(MEMBER), as_user(ADMIN)
    token = pair(client, member)
    run_id = upload(client, token, nexlog()).json()["id"]
    other = upload(client, pair(client, admin), nexlog(dungeon="Anderer Dungeon")).json()["id"]
    file = tmp_path / "data" / "runs" / f"{run_id}.nexlog.gz"
    assert file.exists()

    assert member.delete(f"/api/runs/{other}", headers=ORIGIN).status_code == 403
    assert member.get(f"/api/runs/{other}").json()["can_delete"] is False
    assert member.delete(f"/api/runs/{run_id}", headers=ORIGIN).status_code == 204
    assert not file.exists() and member.get(f"/api/runs/{run_id}").status_code == 404
    assert admin.delete(f"/api/runs/{other}", headers=ORIGIN).status_code == 204  # Admins dürfen alles


def test_unbekannte_dungeons_mit_namen_aus_nexproto(client, as_user):
    # Ältere Daemons schicken „Dungeon <ID>“, wenn A2Tools die ID nicht kennt; der Hub ergänzt beim Anzeigen
    member = as_user(MEMBER)
    token = pair(client, member)
    known = upload(client, token, nexlog(dungeon_id=610062, dungeon="Dungeon 610062")).json()["id"]
    upload(client, token, nexlog(dungeon_id=1, dungeon="Dungeon 1", start_ms=1_792_000_000_000))
    assert [x["dungeon"] for x in member.get("/api/runs").json()] == ["Shattered Arkanis", "Dungeon 1"]
    url = member.post(f"/api/runs/{known}/share", headers=ORIGIN).json()["share_url"]
    assert client.get(f"/api/public/runs/{url.rsplit('/', 1)[1]}").json()["dungeon"] == "Shattered Arkanis"


def test_teilen_und_zurueckziehen(client, as_user):
    member, admin = as_user(MEMBER), as_user(ADMIN)
    run_id = upload(client, pair(client, member), nexlog()).json()["id"]
    assert member.get(f"/api/runs/{run_id}").json()["share_url"] is None

    url = member.post(f"/api/runs/{run_id}/share", headers=ORIGIN).json()["share_url"]
    assert url.startswith(f"{BASE}/r/") and member.get(f"/api/runs/{run_id}").json()["share_url"] == url
    # Nochmal teilen gibt denselben Link
    assert member.post(f"/api/runs/{run_id}/share", headers=ORIGIN).json()["share_url"] == url

    token = url.rsplit("/", 1)[1]
    public = client.get(f"/api/public/runs/{token}")  # ohne Login
    assert public.status_code == 200 and "noindex" in public.headers["x-robots-tag"]
    body = public.json()
    assert body["dungeon"] == "Ferocious Horn Den" and body["summary"]["players"][1]["name"] == "Moonlin"
    assert "uploader" not in body and "id" not in body and "size" not in body

    assert member.delete(f"/api/runs/{run_id}/share", headers=ORIGIN).json() == {"share_url": None}
    assert client.get(f"/api/public/runs/{token}").status_code == 404
    # Neu teilen gibt einen neuen Link, der alte bleibt tot
    new = admin.post(f"/api/runs/{run_id}/share", headers=ORIGIN).json()["share_url"]
    assert new != url and client.get(f"/api/public/runs/{token}").status_code == 404


def test_teilen_nur_hochladende_oder_admins(client, as_user):
    member, admin = as_user(MEMBER), as_user(ADMIN)
    run_id = upload(client, pair(client, admin), nexlog()).json()["id"]
    assert member.post(f"/api/runs/{run_id}/share", headers=ORIGIN).status_code == 403
    assert member.delete(f"/api/runs/{run_id}/share", headers=ORIGIN).status_code == 403
    assert client.post(f"/api/runs/{run_id}/share").status_code == 401


def test_unbekannter_link(client):
    assert client.get("/api/public/runs/gibtsnicht").status_code == 404
    assert client.get("/api/public/runs/" + "x" * 200).status_code == 404


def test_kampf_details(client, as_user):
    member = as_user(MEMBER)
    run_id = upload(client, pair(client, member), nexlog()).json()["id"]
    d = member.get(f"/api/runs/{run_id}/fights/auto_1").json()
    assert d["name"] == "Boss 1" and d["killed"] and d["duration_ms"] == 100_000
    assert d["run_players"] == ["Testheld", "Moonlin"]  # Farbreihenfolge für alle Kämpfe des Runs
    held, moon = d["players"]
    assert (held["name"], held["cls"], held["damage"], held["dps"]) == ("Testheld", "ranger", 750_000, 7_500)
    assert [(x["name"], x["dot"], x["share"], x["hits"], x["crit"], x["back"], x["double"])
            for x in held["skills"]] == \
        [("Pfeilhagel", False, 66.7, 10, 40.0, 50.0, 10.0), ("Gift", True, 33.3, 20, 0.0, 0.0, 0.0)]
    assert d["deaths"] == [{"name": "Moonlin", "t_ms": 40_000, "revived_ms": 52_000,
                            "skill": None, "warning": None, "lead_ms": None}]  # ohne Radar keine Ursache
    # DPS-Kurve aus den Einzeltreffern: je Sekunde, Länge = Kampfdauer
    series = {p["actor"]: p["damage"] for p in d["timeline"]["players"]}
    assert len(series[1]) == 101 and series[1][0] == 10 and series[2][0] == 5
    # Ohne Einzeltreffer keine Kurve, der Rest geht trotzdem
    assert member.get(f"/api/runs/{run_id}/fights/auto_2").json()["timeline"] is None
    assert member.get(f"/api/runs/{run_id}/fights/gibtsnicht").status_code == 404
    assert client.get(f"/api/runs/{run_id}/fights/auto_1").status_code == 401


def test_kampf_details_faehigkeiten_und_buffs(client, as_user):
    """Was die Kampfdatei über die Summen hinaus hat: Min/Max, Parade, Mehrfachtreffer,
    Spezialisierungen, Zeitpunkte und Buff-Abschnitte."""
    f = fight(1)
    f["targetId"] = 900
    f["details"]["skills"][0].update({"minDmg": 1200, "maxDmg": 90_000, "parry": 2, "multiHitCount": 3,
                                      "multiHitDamage": 7000, "specs": [True, False, False, True, False],
                                      "hitTimestamps": [5200, 200, "x", 700]})
    f["buffs"] = [{"on": 1, "id": 20100, "by": 2, "segs": "-4000,30000,1,0;30000,100000,2,10;kaputt", "up": 100_000},
                  {"on": 900, "id": 790, "by": 1, "segs": "1000,9000,1,1", "up": 8000},
                  {"on": 4711, "id": 1, "by": 0, "segs": "0,1,1,1", "up": 1},     # fremde Figur: weg
                  {"on": [1], "id": 2, "segs": "0,1,1,1"}]                          # kaputt: weg
    log = nexlog()
    from nexproto import unpack
    data = unpack(log).model_dump(mode="json")
    data["fights"][0] = f
    member = as_user(MEMBER)
    run_id = upload(client, pair(client, member), pack(NexLog.model_validate(data))).json()["id"]
    d = member.get(f"/api/runs/{run_id}/fights/auto_1").json()
    s = d["players"][0]["skills"][0]
    assert (s["min"], s["max"], s["avg"], s["parry"], s["multi_hits"], s["multi_damage"]) == \
        (1200, 90_000, 50_000, 20.0, 3, 7000)
    assert s["specs"] == [1, 4] and s["casts"] == [200, 700, 5200]
    assert d["players"][0]["skills"][1]["specs"] == [] and d["players"][0]["skills"][1]["casts"] == []
    assert d["target"] == 900
    assert d["buffs"] == [
        {"actor": 1, "by": 2, "id": 20100, "up": 100_000, "segments": [[-4000, 30000, 1, 0], [30000, 100000, 2, 10]]},
        {"actor": 900, "by": 1, "id": 790, "up": 8000, "segments": [[1000, 9000, 1, 1]]}]


def test_kampf_details_geteilt(client, as_user):
    member = as_user(MEMBER)
    run_id = upload(client, pair(client, member), nexlog()).json()["id"]
    token = member.post(f"/api/runs/{run_id}/share", headers=ORIGIN).json()["share_url"].rsplit("/", 1)[1]
    r = client.get(f"/api/public/runs/{token}/fights/auto_1")
    assert r.status_code == 200 and r.json()["players"][0]["name"] == "Testheld"
    assert "noindex" in r.headers["x-robots-tag"]
    member.delete(f"/api/runs/{run_id}/share", headers=ORIGIN)
    assert client.get(f"/api/public/runs/{token}/fights/auto_1").status_code == 404


def test_meldet_neuen_run_an_den_bot(make_client, fake, as_user):
    import json

    import httpx

    from .test_bot import BOT

    seen: list[httpx.Request] = []

    def bot(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"result": "pending"})

    fake.bot = bot
    with make_client(**BOT) as c:
        token = pair(c, as_user(MEMBER))
        r = upload(c, token, nexlog())
        assert r.status_code == 201
        assert len(seen) == 1 and seen[0].url.path == "/control/run-link"
        assert seen[0].headers["authorization"] == "Bearer " + "s" * 32
        assert json.loads(seen[0].content) == {"dungeon": "Ferocious Horn Den", "start_ms": 1_792_000_300_000,
                                              "url": r.json()["url"]}
        # Dieselbe Datei noch einmal: kein zweiter Link
        assert upload(c, token, nexlog()).status_code == 200 and len(seen) == 1
        # Ohne besiegten Boss postet der Bot nichts, also auch kein Link
        assert upload(c, token, nexlog(bosses_killed=0)).status_code == 201 and len(seen) == 1


def test_bot_fehler_stoert_upload_nicht(make_client, fake, as_user):
    import httpx

    from .test_bot import BOT

    def bot(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("weg")

    fake.bot = bot
    with make_client(**BOT) as c:
        token = pair(c, as_user(MEMBER))
        assert upload(c, token, nexlog()).status_code == 201


def test_todesursache_vom_radar(client, as_user):
    member = as_user(MEMBER)
    # Moonlin stirbt in Kampf 1 bei 40 s; Kampf 1 beginnt bei 1_792_000_300_000
    tod = 1_792_000_340_000
    deaths = [{"t_ms": tod + 1500, "name": "Moonlin", "skill": 1801120, "warning": "Todesmal", "lead_ms": 4100},
              {"t_ms": tod + 1500, "name": "Testheld", "skill": 1}, {"t_ms": tod + 9000, "name": "Moonlin", "skill": 2}]
    run_id = upload(client, pair(client, member), nexlog(deaths=deaths)).json()["id"]
    d = member.get(f"/api/runs/{run_id}/fights/auto_1").json()
    assert d["deaths"][0] == {"name": "Moonlin", "t_ms": 40_000, "revived_ms": 52_000,
                                   "skill": 1801120, "warning": "Todesmal", "lead_ms": 4100}


def test_run_bericht_geht_ueber_den_hub_an_den_bot(make_client, fake, as_user):
    import json

    import httpx

    from .test_bot import BOT

    seen: list[httpx.Request] = []
    fake.bot = lambda request: seen.append(request) or httpx.Response(200, json={"ok": True})
    spieler = [{"name": "Testheld", "cls": "ranger", "damage": 1000, "dps": 10}]
    bericht = {"dungeon": "Ferocious Horn Den", "difficulty": "Normal", "dungeon_id": 600123, "bosses_total": 1,
               "bosses_killed": 1, "complete": True, "start_ms": 1, "end_ms": 2, "fight_ms": 100, "players": spieler}
    with make_client(**BOT, hub_guild_id=4242) as c:
        token = pair(c, as_user(MEMBER))
        run = upload(c, token, nexlog()).json()
        seen.clear()  # der Run-Link für alte NexBoards
        r = c.post(f"/api/runs/{run['id']}/report", json=bericht,
                   headers={"Authorization": f"Bearer {token}", "X-Request-ID": "run-abc123"})
        assert r.status_code == 202 and r.json() == {"forwarded": True}
        assert len(seen) == 1 and seen[0].url.path == "/control/run"
        # Die Kennung des Daemons kommt zurück und geht an den Bot weiter
        assert r.headers["X-Request-ID"] == "run-abc123" and seen[0].headers["X-Request-ID"] == "run-abc123"
        assert json.loads(seen[0].content) == {"guild_id": 4242,
                                              "report": {**bericht, "bosses": [], "image_webp": None},
                                              "url": run["url"]}
        # kaputter Bericht und fremder Run
        bad = c.post(f"/api/runs/{run['id']}/report", json={**bericht, "players": []},
                     headers={"Authorization": f"Bearer {token}"})
        assert bad.status_code == 422
        assert c.post("/api/runs/9999/report", json=bericht,
                      headers={"Authorization": f"Bearer {token}"}).status_code == 404


def test_dungeon_kennzahlen_und_filter(client, as_user):
    member = as_user(MEMBER)
    token = pair(client, member)
    upload(client, token, nexlog())
    upload(client, token, nexlog(start_ms=1_792_000_400_000))
    upload(client, token, nexlog(dungeon_id=600124, start_ms=1_792_100_000_000, end_ms=1_792_100_200_000))
    stats = member.get("/api/runs/dungeons").json()
    assert [(s["dungeon_id"], s["runs"], s["complete"], s["kills"], s["wipes"], s["players"]) for s in stats] == \
        [(600124, 1, 1, 1, 1, 2), (600123, 2, 2, 2, 2, 2)]
    assert stats[1]["fastest_ms"] == 300_000 and stats[1]["difficulty"] == "Normal"
    assert [s["dungeon_id"] for s in member.get("/api/runs/dungeons?since_ms=1792050000000").json()] == [600124]

    runs = member.get("/api/runs?dungeon_id=600123").json()
    assert len(runs) == 2 and {r["dungeon_id"] for r in runs} == {600123}
    assert runs[0]["results"] == [True, False] and runs[0]["classes"] == ["ranger", "cleric"]
    assert len(member.get("/api/runs?since_ms=1792050000000").json()) == 1
    assert client.get("/api/runs/dungeons").status_code == 401


def kampf_mit_allem() -> bytes:
    """Kampf 1 mit Heilung, erlittenem Schaden, Abwehr-Werten je Fähigkeit, Stagger und Ping."""
    f = fight(1)
    f["actors"][0].update({"level": 45, "gearScore": 2933, "combatPower": 212_238, "partyHeal": 0, "regen": 1500,
                           "damageReceived": 83_650, "hitsReceived": 20,
                           "received": {"shieldBlock": 3, "perfectBlock": 1, "parry": 2, "perfectParry": 0,
                                        "ironWall": 5}})
    f["actors"][1].update({"level": 44, "partyHeal": 4000, "damageReceived": 1000, "hitsReceived": 2})
    f["details"]["skills"][0].update({"shieldBlock": 2, "perfectBlock": 1, "ironWall": 5, "regeneration": 1,
                                      "miss": 3, "resist": 1, "regen": 250})
    f["details"]["healSkills"] = [
        {"actorId": 2, "code": 12720000, "name": "Heilendes Licht", "dmg": 30_000, "time": 6, "crit": 3},
        {"actorId": 2, "code": 12730000, "name": "Schild", "dmg": 10_000, "time": 4},
        {"actorId": 1, "code": 14000000, "name": "Selbstheilung", "dmg": 5_000, "time": 1},
        {"actorId": 2, "code": 12740000, "name": "Nichts", "dmg": 0, "time": 0}]
    f["details"]["pingHistory"] = [{"tsMs": 1000, "pingMs": 20}, {"tsMs": 6000, "pingMs": 60}, {"tsMs": "x"}]
    f["stagger"] = [{"entity": 900, "mobCode": 2400001, "max": 840, "start": -2000, "end": 10_500,
                     "result": "break", "hits": [{"t": 0, "actor": 1, "skill": 1, "value": 35},
                                                 {"t": 10, "actor": 1, "skill": 1, "value": 5},
                                                 {"t": 20, "actor": 2, "skill": 2, "value": 60},
                                                 {"t": 30, "actor": 4711, "skill": 9, "value": 99}]},
                    {"entity": 900, "max": 840, "start": 20_000, "end": 30_000, "result": "reset", "ended": "reset",
                     "missing": 300, "hits": []}]
    from nexproto import unpack
    data = unpack(nexlog()).model_dump(mode="json")
    data["fights"][0] = f
    return pack(NexLog.model_validate(data))


def test_kampf_details_heilung_erlitten_stagger_ping(client, as_user):
    member = as_user(MEMBER)
    run_id = upload(client, pair(client, member), kampf_mit_allem()).json()["id"]
    d = member.get(f"/api/runs/{run_id}/fights/auto_1").json()
    held, moon = d["players"]
    assert (held["level"], held["gear_score"], held["combat_power"]) == (45, 2933, 212_238)
    assert (moon["level"], moon["gear_score"], moon["combat_power"]) == (44, None, None)
    assert (held["taken"], held["taken_hits"]) == (83_650, 20)
    assert held["blocked"] == {"shield_block": 3, "perfect_block": 1, "parry": 2, "perfect_parry": 0,
                               "iron_wall": 5}
    assert (held["stagger"], moon["stagger"]) == (40, 60)
    s = held["skills"][0]
    assert (s["shield_block"], s["perfect_block"], s["iron_wall"], s["regeneration"]) == (20.0, 10.0, 50.0, 10.0)
    assert (s["miss"], s["resist"], s["regen"], s["stagger"]) == (3, 1, 250, 40)
    # Heilung: je Spieler mit Summe, HPS und Fähigkeiten, die größte zuerst; Fähigkeiten ohne Heilung fallen weg
    heal = d["heal"]
    assert [(h["name"], h["heal"], h["hps"]) for h in heal] == [("Moonlin", 40_000, 400), ("Testheld", 5000, 50)]
    assert [(k["name"], k["heal"], k["hits"], k["crit"], k["share"]) for k in heal[0]["skills"]] == \
        [("Heilendes Licht", 30_000, 6, 50.0, 75.0), ("Schild", 10_000, 4, 0.0, 25.0)]
    assert (heal[0]["party_heal"], heal[1]["regen"]) == (4000, 1500)
    assert [(w["start_ms"], w["end_ms"], w["max"], w["result"], w["missing"]) for w in d["stagger"]] == \
        [(-2000, 10_500, 840, "break", 0), (20_000, 30_000, 840, "reset", 300)]
    assert d["ping"] == {"avg": 40, "max": 60, "points": [[1000, 20], [6000, 60]]}
    # ohne diese Daten: leer, nichts bricht
    other = member.get(f"/api/runs/{run_id}/fights/auto_2").json()
    assert other["heal"] == [] and other["stagger"] == [] and other["ping"] is None
    assert other["players"][0]["taken"] == 0 and other["players"][0]["blocked"] is None


def test_run_uebersicht_mit_heilung_und_erlittenem(client, as_user):
    member = as_user(MEMBER)
    run_id = upload(client, pair(client, member), kampf_mit_allem()).json()["id"]
    body = member.get(f"/api/runs/{run_id}/overview").json()
    assert [(h["player"], h["cls"], h["amount"]) for h in body["heal"]] == \
        [("Moonlin", "cleric", 40_000), ("Testheld", "ranger", 5000)]
    assert [(h["player"], h["amount"]) for h in body["taken"]] == [("Testheld", 83_650), ("Moonlin", 1000)]


def test_run_uebersicht_mit_toden_und_faehigkeiten(client, as_user):
    member = as_user(MEMBER)
    run_id = upload(client, pair(client, member), nexlog()).json()["id"]
    body = member.get(f"/api/runs/{run_id}/overview").json()
    assert [(d["fight"], d["name"], d["cls"], d["t_ms"]) for d in body["deaths"]] == \
        [("auto_1", "Moonlin", "cleric", 40_000), ("auto_2", "Moonlin", "cleric", 40_000)]
    top = body["skills"][0]
    assert (top["name"], top["player"], top["cls"], top["damage"]) == ("Pfeilhagel", "Testheld", "ranger", 750_000)
    assert client.get(f"/api/runs/{run_id}/overview").status_code == 401
    assert member.get("/api/runs/999999/overview").status_code == 404


def test_dungeon_namen_von_abyss_logs(client, as_user):
    member = as_user(MEMBER)
    upload(client, pair(client, member), nexlog())
    assert member.get("/api/runs").json()[0]["difficulty"] == "Normal"  # ohne Abyss Logs: aus der Aufnahme
    member.app.state.dungeon_info = {600123: ("Horn Den", "Conquest [Hard]", "Dungeon")}
    run = member.get("/api/runs").json()[0]
    assert (run["dungeon"], run["difficulty"]) == ("Horn Den", "Conquest [Hard]")
    [stat] = member.get("/api/runs/dungeons").json()
    assert (stat["dungeon"], stat["difficulty"], stat["category"]) == ("Horn Den", "Conquest [Hard]", "Dungeon")
    assert member.get(f"/api/runs/{run['id']}").json()["dungeon"] == "Horn Den"


def test_bestzeit_mit_gruppe_und_run(client, as_user):
    """Zur Bestzeit gehören der Run und seine Spieler, damit die Karte zeigen kann, wer sie gelaufen ist."""
    member = as_user(MEMBER)
    token = pair(client, member)
    slow = upload(client, token, nexlog(start_ms=1_792_000_000_000, end_ms=1_792_000_500_000)).json()["id"]
    fast = upload(client, token, nexlog(start_ms=1_792_001_000_000, end_ms=1_792_001_200_000)).json()["id"]
    [stat] = member.get("/api/runs/dungeons").json()
    players = next(r["players"] for r in member.get("/api/runs").json() if r["id"] == fast)
    assert (stat["fastest_ms"], stat["fastest_run_id"], stat["fastest_players"]) == (200_000, fast, players)
    assert players and slow != fast
