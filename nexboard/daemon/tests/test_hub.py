"""NexHub-Anbindung gegen einen nachgebauten Hub (gleiche Endpunkte wie hub/api, routes/devices.py)."""
import asyncio
import base64

import pytest
from aiohttp import web
from pydantic import ValidationError

from deckbar_daemon import hub as hubmod
from deckbar_daemon.feed_buffer import FeedBuffer
from deckbar_daemon.hub import DropFeed, Hub, HubError, drop_row, loot_drop


async def fake_hub(polls_until_approved: int = 1):
    """Hub, der nach `polls_until_approved` Nachfragen bestätigt; merkt sich, was ankam."""
    seen = {"pair": [], "polls": 0, "auth": [], "deleted": False, "valid": True}

    async def pair(request):
        seen["pair"].append(await request.json())
        return web.json_response({"device_code": "dc", "user_code": "BCDF-GHJK",
                                  "verification_uri": "http://x/hub/geraete",
                                  "verification_uri_complete": "http://x/hub/geraete?code=BCDF-GHJK",
                                  "expires_in": 600, "interval": 0})

    async def poll(request):
        body = await request.json()
        if body["device_code"] != "dc":
            return web.json_response({"detail": "Kopplung abgelaufen"}, status=410)
        seen["polls"] += 1
        if seen["polls"] < polls_until_approved:
            return web.json_response({"status": "pending"})
        return web.json_response({"status": "approved", "token": "geraete-token", "device_id": 1, "device_name": "PC"})

    async def me(request):
        seen["auth"].append((request.headers.get("Authorization"), request.headers.get("X-NexBoard-Version")))
        if not seen["valid"] or request.headers.get("Authorization") != "Bearer geraete-token":
            return web.json_response({"detail": "Gerät unbekannt"}, status=401)
        if request.method == "DELETE":
            seen["deleted"] = True
            return web.Response(status=204)
        return web.json_response({"id": 1, "name": "PC", "owner": "Testheld"})

    app = web.Application()
    app.router.add_post("/api/devices/pair", pair)
    app.router.add_post("/api/devices/pair/poll", poll)
    app.router.add_route("*", "/api/devices/me", me)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    return runner, f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}", seen


async def wait_for(cond, timeout=3.0):
    for _ in range(int(timeout / 0.01)):
        if cond():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("Bedingung nicht erreicht")


@pytest.fixture(autouse=True)
def fast_poll(monkeypatch):
    monkeypatch.setattr(hubmod, "MIN_POLL_S", 0.0)


async def test_koppeln_von_anfang_bis_ende(tmp_path):
    runner, url, seen = await fake_hub(polls_until_approved=3)
    hub = Hub(tmp_path)
    try:
        hub.update({"url": url + "/", "name": "Gaming-PC"})
        assert hub.settings.url == url  # Schrägstrich am Ende weg
        await hub.start_pairing()
        assert hub.status == "pairing" and hub.pairing["user_code"] == "BCDF-GHJK"
        assert seen["pair"][0]["name"] == "Gaming-PC"
        await wait_for(lambda: hub.status == "paired")
        assert seen["polls"] == 3 and hub.pairing is None
        assert hub.account == {"device": "PC", "owner": "Testheld"}
        assert seen["auth"][-1][1]  # Version geht mit
        # Token steht in hub.yaml (nur für den Besitzer lesbar), nie in info()
        assert (tmp_path / "hub.yaml").stat().st_mode & 0o777 == 0o600
        assert "geraete-token" in (tmp_path / "hub.yaml").read_text()
        assert "geraete-token" not in str(hub.info())
        # Neustart: Token bleibt
        assert Hub(tmp_path).settings.token == "geraete-token"
    finally:
        await hub.close()
        await runner.cleanup()


async def test_abkoppeln_meldet_ab_und_vergisst_das_token(tmp_path):
    runner, url, seen = await fake_hub()
    hub = Hub(tmp_path)
    try:
        hub.update({"url": url})
        await hub.start_pairing()
        await wait_for(lambda: hub.status == "paired")
        await hub.unpair()
        assert seen["deleted"] and hub.status == "unpaired" and hub.settings.token == ""
        assert Hub(tmp_path).settings.token == ""
    finally:
        await hub.close()
        await runner.cleanup()


async def test_im_hub_entfernt(tmp_path):
    runner, url, seen = await fake_hub()
    hub = Hub(tmp_path)
    try:
        hub.update({"url": url})
        await hub.start_pairing()
        await wait_for(lambda: hub.status == "paired")
        seen["valid"] = False
        await hub.check()
        assert hub.status == "unpaired" and "entfernt" in hub.detail and hub.settings.token == ""
    finally:
        await hub.close()
        await runner.cleanup()


async def test_hub_nicht_erreichbar(tmp_path):
    hub = Hub(tmp_path)
    hub.save(hub.settings.model_copy(update={"url": "http://127.0.0.1:9", "token": "t"}))
    try:
        await hub.check()
        assert hub.status == "offline" and hub.settings.token == "t"  # Token bleibt, Hub ist nur weg
        with pytest.raises(HubError, match="nicht erreichbar"):
            await hub.start_pairing()
    finally:
        await hub.close()


async def test_neue_adresse_heisst_neu_koppeln(tmp_path):
    hub = Hub(tmp_path)
    hub.save(hub.settings.model_copy(update={"url": "https://a.example.com", "token": "t"}))
    hub.update({"name": "Anderer Name"})
    assert hub.settings.token == "t"
    hub.update({"url": "https://b.example.com"})
    assert hub.settings.token == "" and hub.status == "unpaired"


@pytest.mark.parametrize("url", ["http://hub.example.com", "ftp://x", "https://hub.example.com/pfad", "kein-url"])
def test_unsichere_oder_falsche_adressen(tmp_path, url):
    with pytest.raises(ValidationError):
        Hub(tmp_path).update({"url": url})


@pytest.mark.parametrize("url", ["https://hub.example.com", "http://localhost:8080", "http://127.0.0.1:8080", ""])
def test_erlaubte_adressen(tmp_path, url):
    assert Hub(tmp_path).update({"url": url}).url == url


async def test_abgelaufener_code(tmp_path):
    runner, url, _ = await fake_hub(polls_until_approved=10**6)
    hub = Hub(tmp_path)
    try:
        hub.update({"url": url})
        await hub.start_pairing()
        # Code abgelaufen: der Hub antwortet auf das nächste Nachfragen mit 410
        hub._poll_task.cancel()
        hub._poll_task = asyncio.create_task(hub._poll("anderer-code", 0, 600))
        await wait_for(lambda: hub.status == "unpaired")
        assert hub.pairing is None and "abgelaufen" in hub.detail
    finally:
        await hub.close()
        await runner.cleanup()


# ---------------------------------------------------------------- Runs hochladen
import json  # noqa: E402

from nexproto import unpack  # noqa: E402

from deckbar_daemon.run_model import Run, parse_fight  # noqa: E402

from test_runs import DUNGEON, fight  # noqa: E402


async def fake_runs_hub(*statuses, parses: dict | None = None):
    """Nimmt Runs an (POST /api/runs) und antwortet der Reihe nach mit `statuses` (danach 201). Mit `parses`
    kennt er auch GET /api/parses/device/runs/{id}, sonst 404 wie ein Hub ohne Parses."""
    got, answers = [], list(statuses)

    async def runs(request):
        got.append(await request.read())
        status = answers.pop(0) if answers else 201
        if status == 201:
            return web.json_response({"id": len(got), "url": f"http://hub/hub/runs/{len(got)}", "duplicate": False},
                                     status=201)
        return web.json_response({"detail": "kaputt"}, status=status)

    async def report(request):
        got.append(("report", int(request.match_info["run_id"]), await request.json()))
        return web.json_response({"forwarded": True}, status=202)

    async def run_parses(request):
        got.append(("parses", int(request.match_info["run_id"]), request.headers.get("Authorization")))
        return web.json_response(parses)

    app = web.Application()
    app.router.add_post("/api/runs", runs)
    app.router.add_post("/api/runs/{run_id}/report", report)
    if parses is not None:
        app.router.add_get("/api/parses/device/runs/{run_id}", run_parses)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    return runner, f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}", got


def history_run(root):
    """Zwei Bosskämpfe als Kampfdateien auf der Platte (wie deckbar-capture), Treffer nur zum ersten."""
    hist = root / "aion2" / "history"
    hist.mkdir(parents=True)
    (root / "aion2" / "hits").mkdir()
    raw = [fight(2400011, 0, dur_s=60), fight(2400012, 120, dur_s=90, dmg=(400, 600))]
    for f in raw:
        (hist / f"{f['id']}.json").write_text(json.dumps(f))
    (root / "aion2" / "hits" / f"{raw[0]['id']}.json").write_text(json.dumps({
        "version": 1, "fight": raw[0]["id"], "target": 5, "start_ms": raw[0]["startTimeMs"],
        "columns": ["t_ms", "actor", "owner", "skill", "damage", "multi", "flags"], "flags": {"crit": 1},
        "rows": [[100, 1, 0, 1, 600, 0, 1], [200, 2, 0, 2, 400, 0, 0]]}))
    run = Run(DUNGEON)
    run.fights = [parse_fight(f) for f in raw]
    run.complete = True
    run.rename({"Mo***n|ranger": "Morgan"})
    return run, hist


def uploading_hub(tmp_path, url):
    hub = Hub(tmp_path / "cfg", outbox=tmp_path / "outbox")
    (tmp_path / "cfg").mkdir(exist_ok=True)
    hub.save(hub.settings.model_copy(update={"url": url, "token": "geraete-token", "upload": True}))
    hub.enabled = True
    return hub


async def test_run_wird_als_nexlog_hochgeladen(tmp_path):
    runner, url, got = await fake_runs_hub()
    hub = uploading_hub(tmp_path, url)
    run, hist = history_run(tmp_path)
    hub.history_dir = lambda: hist
    tod = {"t_ms": run.start_ms + 1000, "name": "Morgan", "skill": 1801120, "warning": "Todesmal", "lead_ms": 4100}
    hub.deaths = lambda start_ms, end_ms: [tod] if start_ms <= tod["t_ms"] <= end_ms else []
    # Würfel-Beute aus dem Feed des Mitschnitts: nur „steht zum Würfeln“ zählt, auch kurz nach dem letzten Boss
    loot = FeedBuffer("lootRoll", loot_drop)
    hub.loot = loot.between
    opened = {"type": "open", "rollId": "ab", "itemId": 110430050, "count": 1, "endsAt": 0}
    won = {"type": "won", "rollId": "ab", "itemId": 110430050, "player": {"serverId": 2302, "name": "Morgan"}}
    earlier = {"type": "open", "rollId": "cd", "itemId": 7, "count": 1, "endsAt": 0}
    for at, roll in ((run.end_ms + 5_000, opened), (run.end_ms + 9_000, won), (run.start_ms - 60_000, earlier)):
        await loot.on_capture("plugin_feed", {"event": "lootRoll", "data": roll, "at": at})
    await loot.on_capture("plugin_feed", {"event": "deathRecap", "data": opened, "at": run.end_ms})  # andere Art
    try:
        await hub.on_fight({"rows": [{"name": "Gamunex", "cls": "chanter", "you": True}, {"name": "Morgan"}]})
        await hub.publish(run)
        assert hub.info()["outbox"] == 1
        await hub.flush_outbox()
        assert hub.info()["outbox"] == 0 and hub.last_upload["ok"] and hub.last_upload["url"].endswith("/runs/1")

        log = unpack(got[0])
        assert log.run.dungeon_id == DUNGEON and log.run.bosses_total == 2 and log.run.complete
        assert log.you.name == "Gamunex" and log.names == {"Mo***n|ranger": "Morgan"}
        assert [f.id for f in log.fights] == [f.id for f in run.fights]
        assert list(log.hits) == [run.fights[0].id] and len(log.hits[run.fights[0].id].rows) == 2
        assert [d.model_dump() for d in log.deaths] == [tod]  # Todesursachen vom Radar
        # nur der Gegenstand dieses Runs, ohne den Namen der Gewinnerin
        assert [d.model_dump() for d in log.loot] == [{"t_ms": run.end_ms + 5_000, "item_id": 110430050, "count": 1}]
    finally:
        await hub.close()
        await runner.cleanup()


def test_drop_row():
    ev = {"tMs": 5, "dungeon": 1, "mob": 42, "itemId": 100, "count": 2, "owner": "Morgan"}
    assert drop_row(ev, 7) == {"t_ms": 7, "mob": 42, "item_id": 100, "count": 2, "owner": "Morgan"}
    for bad in (0, -1, None, "2", 1.5):
        assert drop_row({**ev, "count": bad}, 7) is None
    assert drop_row({**ev, "owner": "x" * 65}, 7) is None
    assert drop_row({**ev, "owner": "x" * 64}, 7)["owner"] == "x" * 64
    assert drop_row({k: v for k, v in ev.items() if k != "itemId"}, 7) is None
    assert drop_row({**ev, "owner": ""}, 7) is None


async def test_run_nimmt_drops_mit(tmp_path):
    runner, url, got = await fake_runs_hub()
    hub = uploading_hub(tmp_path, url)
    run, hist = history_run(tmp_path)
    hub.history_dir = lambda: hist
    drops = FeedBuffer("drop", drop_row)
    hub.drops = drops.between
    ev = {"tMs": 0, "dungeon": DUNGEON, "mob": 42, "itemId": 100, "count": 1, "owner": "Morgan"}
    for at, item in ((run.start_ms + 1_000, 100), (run.end_ms + 5_000, 101), (run.start_ms - 60_000, 7)):
        await drops.on_capture("plugin_feed", {"event": "drop", "data": {**ev, "itemId": item}, "at": at})
    try:
        await hub.publish(run)
        await hub.flush_outbox()
        log = unpack(got[0])
        assert [d.model_dump() for d in log.drops] == [
            {"t_ms": run.start_ms + 1_000, "mob": 42, "item_id": 100, "count": 1, "owner": "Morgan"},
            {"t_ms": run.end_ms + 5_000, "mob": 42, "item_id": 101, "count": 1, "owner": "Morgan"}]
        hub.drops = lambda start_ms, end_ms: None  # Quelle ist nicht der eigene Mitschnitt
        await hub.publish(run)
        await hub.flush_outbox()
        assert unpack(got[1]).drops is None
    finally:
        await hub.close()
        await runner.cleanup()


DROP = {"tMs": 0, "dungeon": DUNGEON, "mob": 42, "itemId": 100, "count": 1, "owner": "Morgan"}


async def capture_says(feed, kind, payload=None):
    await feed.on_capture(kind, payload if payload is not None else {})


async def test_drops_erst_nach_ansage_des_mitschnitts(tmp_path):
    feed = DropFeed()
    hub = Hub(tmp_path)
    hub.drops = feed.between
    await capture_says(feed, "hello", {"features": []})
    await capture_says(feed, "plugin_feed", {"event": "drop", "data": DROP, "at": 1_000})
    assert hub.drops(0, 10_000) is None  # altes Programm ohne Drops: nicht „nichts gefallen“
    assert feed.party is None
    await capture_says(feed, "plugin_feed", {"event": "dropFeed", "data": {"party": True, "own": True}, "at": 2_000})
    assert feed.party is True
    rows = hub.drops(0, 10_000)
    assert [r["item_id"] for r in rows] == [100]
    assert hub.drops(5_000, 10_000) == []  # angesagt, aber nichts gefallen


async def test_drops_ohne_gruppe_bei_ansage_ohne_patch():
    feed = DropFeed()
    await capture_says(feed, "hello")
    await capture_says(feed, "plugin_feed", {"event": "dropFeed", "data": {"party": False, "own": True}, "at": 1})
    assert feed.party is False
    assert feed.between(0, 10) == []


async def test_ansage_ohne_eigene_beute_gilt_als_nicht_mitgeschrieben():
    # deckbar-capture vor dem 30.11.2026: sagte Drops an, lieferte in Dungeons aber nie welche
    feed = DropFeed()
    await capture_says(feed, "hello")
    await capture_says(feed, "plugin_feed", {"event": "dropFeed", "data": {"party": True}, "at": 1})
    assert feed.between(0, 10) is None


async def test_neu_gestarteter_mitschnitt_muss_neu_ansagen():
    feed = DropFeed()
    await capture_says(feed, "hello")
    await capture_says(feed, "plugin_feed", {"event": "dropFeed", "data": {"party": True, "own": True}, "at": 1})
    await capture_says(feed, "plugin_feed", {"event": "drop", "data": DROP, "at": 1_000})
    assert len(feed.between(0, 10_000)) == 1
    await capture_says(feed, "hello")  # Mitschnitt neu gestartet, vielleicht ein altes Programm
    assert feed.between(0, 10_000) is None
    await capture_says(feed, "plugin_feed", {"event": "dropFeed", "data": {"party": True, "own": True}, "at": 2})
    assert len(feed.between(0, 10_000)) == 1


async def test_ohne_einstellung_oder_kopplung_wird_nichts_verpackt(tmp_path):
    hub = uploading_hub(tmp_path, "http://127.0.0.1:9")
    run, hist = history_run(tmp_path)
    hub.history_dir = lambda: hist
    hub.update({"upload": False})
    await hub.publish(run)
    hub.update({"upload": True})
    hub.enabled = False  # Modul aus
    await hub.publish(run)
    assert not (tmp_path / "outbox").exists()


async def test_fehlschlag_bleibt_im_postausgang(tmp_path):
    runner, url, got = await fake_runs_hub(503)
    hub = uploading_hub(tmp_path, url)
    run, hist = history_run(tmp_path)
    hub.history_dir = lambda: hist
    try:
        await hub.publish(run)
        await hub.flush_outbox()
        assert hub.info()["outbox"] == 1 and not hub.last_upload["ok"] and hub._failures == 1
        await hub.flush_outbox()  # zweiter Versuch klappt
        assert hub.info()["outbox"] == 0 and len(got) == 2 and hub._failures == 0
    finally:
        await hub.close()
        await runner.cleanup()


async def test_hub_nicht_erreichbar_behaelt_den_run(tmp_path):
    hub = uploading_hub(tmp_path, "http://127.0.0.1:9")
    run, hist = history_run(tmp_path)
    hub.history_dir = lambda: hist
    try:
        await hub.publish(run)
        await hub.flush_outbox()
        assert hub.info()["outbox"] == 1 and "nicht erreichbar" in hub.last_upload["text"]
    finally:
        await hub.close()


async def test_abgelehnter_run_wird_beiseitegelegt(tmp_path):
    runner, url, got = await fake_runs_hub(422)
    hub = uploading_hub(tmp_path, url)
    run, hist = history_run(tmp_path)
    hub.history_dir = lambda: hist
    try:
        await hub.publish(run)
        await hub.flush_outbox()
        assert hub.info()["outbox"] == 0 and len(list((tmp_path / "outbox" / "abgelehnt").iterdir())) == 1
        assert "lehnt" in hub.last_upload["text"]
        await hub.flush_outbox()
        assert len(got) == 1  # nicht noch einmal geschickt
    finally:
        await hub.close()
        await runner.cleanup()


def test_postausgang_hat_eine_obergrenze(tmp_path, monkeypatch):
    monkeypatch.setattr(hubmod, "OUTBOX_MAX_BYTES", 250)
    hub = Hub(tmp_path, outbox=tmp_path / "outbox")
    for start in (1, 2, 3):
        hub._enqueue(f"{start}-600022.nexlog.gz", b"x" * 100)
    assert [p.name for p in hub._queued()] == ["2-600022.nexlog.gz", "3-600022.nexlog.gz"]


async def test_fehlende_kampfdatei(tmp_path):
    hub = uploading_hub(tmp_path, "http://127.0.0.1:9")
    run, hist = history_run(tmp_path)
    (hist / f"{run.fights[1].id}.json").unlink()
    hub.history_dir = lambda: hist
    await hub.publish(run)
    assert hub.info()["outbox"] == 0 and "nicht verpackt" in hub.last_upload["text"]


async def test_run_bericht_geht_nach_dem_upload_an_den_hub(tmp_path, monkeypatch):
    from deckbar_daemon import run_image as runs_mod

    monkeypatch.setattr(runs_mod, "render_run", lambda r: b"RIFF\0\0\0\0WEBPbild")
    runner, url, got = await fake_runs_hub()
    hub = uploading_hub(tmp_path, url)
    hub.save(hub.settings.model_copy(update={"discord": True}))
    run, hist = history_run(tmp_path)
    hub.history_dir = lambda: hist
    try:
        await hub.publish(run)
        assert sorted(p.name.split(".", 1)[1] for p in (tmp_path / "outbox").iterdir()) == ["nexlog.gz", "report.json"]
        await hub.flush_outbox()
        kind, run_id, report = got[1]
        assert (kind, run_id) == ("report", 1) and report["dungeon_id"] == DUNGEON and report["image_webp"]
        assert list((tmp_path / "outbox").iterdir()) == []  # beides weg
    finally:
        await runner.cleanup()
        await hub.close()


async def test_run_bild_bekommt_nach_dem_upload_die_parses(tmp_path, monkeypatch):
    """Nach dem Upload holt das NexBoard die Parses des Runs und malt das Bild für Discord damit neu."""
    from deckbar_daemon import hub as hub_mod
    from deckbar_daemon import run_image as runs_mod

    monkeypatch.setattr(runs_mod, "render_run", lambda r: b"RIFF\0\0\0\0WEBPohne")
    rendered = []
    monkeypatch.setattr(hub_mod, "render_run",
                        lambda r, parses: rendered.append(parses) or b"RIFF\0\0\0\0WEBPmit")
    answer = {"bosses": {"2400011": {"Morgan": {"eu": 87, "guild": None}, "Gamunex": {"eu": None, "guild": None}},
                         "kaputt": {"X": {"eu": 1}}, "2400012": {"Gamunex": "falsch"}}}
    runner, url, got = await fake_runs_hub(parses=answer)
    hub = uploading_hub(tmp_path, url)
    hub.save(hub.settings.model_copy(update={"discord": True}))
    run, hist = history_run(tmp_path)
    hub.history_dir = lambda: hist
    try:
        await hub.publish(run)
        await hub.flush_outbox()
        assert got[1][0] == "parses" and got[1][1] == 1 and got[1][2].startswith("Bearer ")
        assert rendered == [{2400011: {"Morgan": (87, None)}}]  # nur Zahlen, Unsinn fliegt raus
        kind, _, report = got[2]
        assert kind == "report" and base64.b64decode(report["image_webp"]).endswith(b"WEBPmit")
        assert hub._report_runs == {}
    finally:
        await runner.cleanup()
        await hub.close()


async def test_ohne_parses_bleibt_das_erste_bild(tmp_path, monkeypatch):
    """Hub ohne Parses (404) oder nach einem Neustart (Run nicht mehr im Speicher): Bild wie vorher."""
    from deckbar_daemon import hub as hub_mod
    from deckbar_daemon import run_image as runs_mod

    monkeypatch.setattr(runs_mod, "render_run", lambda r: b"RIFF\0\0\0\0WEBPohne")
    monkeypatch.setattr(hub_mod, "render_run", lambda r, parses: pytest.fail("ohne Parses nicht neu malen"))
    runner, url, got = await fake_runs_hub()
    hub = uploading_hub(tmp_path, url)
    hub.save(hub.settings.model_copy(update={"discord": True}))
    run, hist = history_run(tmp_path)
    hub.history_dir = lambda: hist
    try:
        await hub.publish(run)
        await hub.flush_outbox()
        kind, _, report = got[1]
        assert kind == "report" and base64.b64decode(report["image_webp"]).endswith(b"WEBPohne")
    finally:
        await runner.cleanup()
        await hub.close()


def test_discord_schalter_aus_der_web_ui(tmp_path):
    """Der Schalter „In Discord posten“ (web/js/modules/hub.js) speichert `discord` und zeigt ihn wieder an."""
    hub = Hub(tmp_path)
    assert hub.info()["settings"]["discord"] is False
    hub.update({"upload": True, "discord": True, "token": "darf-nicht-durch"})
    assert hub.info()["settings"]["discord"] is True
    again = Hub(tmp_path)
    assert again.settings.discord is True and again.settings.token == ""
    hub.update({"discord": False})
    assert Hub(tmp_path).settings.discord is False


async def test_api_stand_und_kennung_gehen_mit(tmp_path):
    from nexproto.hubapi import API_HEADER, HUB_API, REQUEST_ID_HEADER

    headers = []

    async def runs(request):
        headers.append(("run", request.headers.get(API_HEADER), request.headers.get(REQUEST_ID_HEADER)))
        return web.json_response({"id": 1, "url": "http://hub/hub/runs/1", "duplicate": False}, status=201)

    async def report(request):
        headers.append(("report", request.headers.get(API_HEADER), request.headers.get(REQUEST_ID_HEADER)))
        return web.json_response({"forwarded": True}, status=202)

    app = web.Application()
    app.router.add_post("/api/runs", runs)
    app.router.add_post("/api/runs/{run_id}/report", report)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    hub = uploading_hub(tmp_path, f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}")
    hub._enqueue("1-600022.nexlog.gz", b"x")
    hub._enqueue_report("1-600022", "{}")
    try:
        await hub.flush_outbox()
        (_, api, rid), (kind, _, report_rid) = headers
        assert api == str(HUB_API) and len(rid) == 12
        assert kind == "report" and report_rid == rid  # Upload und Bericht tragen dieselbe Kennung
    finally:
        await hub.close()
        await runner.cleanup()


async def test_veraltetes_nexboard_behaelt_die_runs(tmp_path):
    runner, url, _ = await fake_runs_hub(426)
    hub = uploading_hub(tmp_path, url)
    hub._enqueue("1-600022.nexlog.gz", b"x")
    try:
        await hub.flush_outbox()
        assert hub.info()["outbox"] == 1 and hub._failures == 0  # kein Wiederholen im Minutentakt
        assert hub.last_upload["text"] == "kaputt"  # Text des Hubs, dort steht „bitte aktualisieren“
    finally:
        await hub.close()
        await runner.cleanup()


async def test_hub_meldet_veraltetes_nexboard(tmp_path):
    async def me(request):
        return web.json_response({"detail": "NexBoard ist zu alt für diesen Hub, bitte aktualisieren"}, status=426)

    app = web.Application()
    app.router.add_get("/api/devices/me", me)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    hub = uploading_hub(tmp_path, f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}")
    try:
        await hub.check()
        assert hub.status == "offline" and "aktualisieren" in hub.detail
        assert hub.settings.token == "geraete-token"  # Kopplung bleibt, nach dem Update geht es weiter
    finally:
        await hub.close()
        await runner.cleanup()


async def fake_fight_hub(answer=None, status: int = 200, delay: float = 0):
    """Kennt POST /api/parses/device/fight; schreibt mit, was ankommt."""
    got = []

    async def fight_parses(request):
        got.append((await request.json(), request.headers.get("Authorization")))
        await asyncio.sleep(delay)
        return web.json_response(answer or {}, status=status)

    app = web.Application()
    app.router.add_post("/api/parses/device/fight", fight_parses)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    return runner, f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}", got


def killed_fight():
    from deckbar_daemon.run_model import parse_fight
    f = parse_fight(fight(2400011, 0, dur_s=60))
    f.players[0].name = "Morgan"
    return f


async def test_parses_nach_einem_kill(tmp_path):
    runner, url, got = await fake_fight_hub({"players": {"Morgan": {"eu": 87, "guild": 60}, "X": "kaputt",
                                                         "Gamunex": {"eu": None, "guild": None}}})
    hub = uploading_hub(tmp_path, url)
    try:
        assert await hub.fight_parses(killed_fight()) == {"Morgan": (87, 60)}
        body, auth = got[0]
        assert body["mob"] == 2400011 and auth == "Bearer geraete-token"
        assert {p["name"] for p in body["players"]} == {"Morgan", "Gamunex"}
        assert all(p["dps"] > 0 for p in body["players"])
    finally:
        await runner.cleanup()
        await hub.close()


async def test_kill_parses_ohne_hub_leer(tmp_path, monkeypatch):
    runner, url, got = await fake_fight_hub(status=404)
    hub = uploading_hub(tmp_path, url)
    try:
        assert await hub.fight_parses(killed_fight()) == {}           # älterer Hub ohne Route
        hub.save(hub.settings.model_copy(update={"token": ""}))
        assert await hub.fight_parses(killed_fight()) == {} and len(got) == 1  # nicht gekoppelt: kein Aufruf
    finally:
        await runner.cleanup()
        await hub.close()
    monkeypatch.setattr(hubmod, "KILL_PARSES_TIMEOUT_S", 0.2)
    runner, url, got = await fake_fight_hub({"players": {}}, delay=1)
    hub = uploading_hub(tmp_path, url)
    try:
        assert await hub.fight_parses(killed_fight()) == {}           # Hub hängt: nach dem Zeitlimit leer
    finally:
        await runner.cleanup()
        await hub.close()


# ------------------------------------------------------------ Inventar

def inventory_feed(name="Navonex", stacks=None) -> dict:
    stacks = stacks if stacks is not None else [
        {"item": 503700031, "count": 173, "place": "bag", "expires": 1_797_379_200_000},
        {"item": 100000001, "count": 2, "place": "warehouse", "expires": None}]
    return {"event": "inventory", "at": 1, "data": {"name": name, "serverId": 2302, "stacks": stacks}}


def test_inventory_body():
    body = hubmod.inventory_body(inventory_feed()["data"])
    assert body == {"name": "Navonex", "server_id": 2302, "stacks": [
        {"item_id": 503700031, "count": 173, "place": "bag", "expires_ms": 1_797_379_200_000},
        {"item_id": 100000001, "count": 2, "place": "warehouse", "expires_ms": None}]}
    assert hubmod.inventory_body(inventory_feed(name="Na***x")["data"]) is None
    assert hubmod.inventory_body(inventory_feed(stacks=[{"item": 1, "count": 0, "place": "bag"}])["data"]) is None
    assert hubmod.inventory_body(inventory_feed(stacks=[{"item": 1, "count": 1, "place": "legion"}])["data"]) is None
    assert hubmod.inventory_body(None) is None


async def fake_inventory_hub(*statuses):
    got, answers = [], list(statuses)

    async def put(request):
        got.append((request.headers.get("Authorization"), await request.json()))
        return web.Response(status=answers.pop(0) if answers else 204)

    app = web.Application()
    app.router.add_put("/api/inventory/device", put)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    return runner, f"http://127.0.0.1:{port}", got


async def test_inventar_geht_gesammelt_an_den_hub(tmp_path, monkeypatch):
    monkeypatch.setattr(hubmod, "INVENTORY_DELAY_S", 0.05)
    monkeypatch.setattr(hubmod, "INVENTORY_RETRY_S", 0.05)
    runner, url, got = await fake_inventory_hub(500)
    hub = uploading_hub(tmp_path, url)
    try:
        await hub.on_capture("plugin_feed", inventory_feed(stacks=[]))
        await hub.on_capture("plugin_feed", inventory_feed())  # kurz danach: nur der neueste Stand geht raus
        await hub.on_capture("plugin_feed", {"event": "loot", "data": {}})  # andere Meldung
        for _ in range(100):
            if len(got) >= 2:
                break
            await asyncio.sleep(0.02)
        assert len(got) == 2  # erst 500, dann erneut
        assert got[1][0] == "Bearer geraete-token" and got[1][1]["name"] == "Navonex"
        assert len(got[1][1]["stacks"]) == 2 and hub._inventory is None
    finally:
        await hub.close()
        await runner.cleanup()


async def test_inventar_nur_mit_hochladen(tmp_path):
    hub = uploading_hub(tmp_path, "http://127.0.0.1:9")
    hub.save(hub.settings.model_copy(update={"upload": False}))
    await hub.on_capture("plugin_feed", inventory_feed())
    assert hub._inventory is None and hub._inventory_task is None


async def test_inventar_geht_mit_jedem_run(tmp_path, monkeypatch):
    monkeypatch.setattr(hubmod, "INVENTORY_DELAY_S", 0.05)
    runner, url, got = await fake_inventory_hub()
    hub = uploading_hub(tmp_path, url)
    try:
        hub.inventory_with_run()  # noch nichts gemeldet: nichts zu senden
        assert hub._inventory_task is None
        await hub.on_capture("plugin_feed", inventory_feed())
        for _ in range(100):
            if got:
                break
            await asyncio.sleep(0.02)
        hub.inventory_with_run()  # nach einem Run derselbe Stand noch einmal, sofort
        for _ in range(100):
            if len(got) >= 2:
                break
            await asyncio.sleep(0.02)
        assert len(got) == 2 and got[0][1] == got[1][1]
    finally:
        await hub.close()
        await runner.cleanup()
