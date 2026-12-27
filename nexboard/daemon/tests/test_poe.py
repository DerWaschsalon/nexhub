"""PoE-Bausteine ohne Spiel: Spielerkennung, Client.txt, Guide-Bau, Tracker, Anzeige, PoB, XP."""
import base64
import zlib
from pathlib import Path, PureWindowsPath

import pytest
from nexcore.settings import SettingsStore
from nexproto.device import guide_icon

from deckbar_daemon.poe.client_log import ClientLog, LevelUp, LoginScreen, ZoneEntered, parse_line
from deckbar_daemon.poe.games import POE1, POE2, RunningGame, linux_path, steam_libraries
from deckbar_daemon.poe.leveling import pob
from deckbar_daemon.poe.leveling.data import default_guide, layouts, load
from deckbar_daemon.poe.leveling.device_view import device_line
from deckbar_daemon.poe.leveling.edition import POE1_LEVELING, POE2_LEVELING, Edition
from deckbar_daemon.poe.leveling.experience import POE2_XP, experience
from deckbar_daemon.poe.leveling.guide import GuideBuilder
from deckbar_daemon.poe.leveling.leveling import Leveling
from deckbar_daemon.poe.leveling.markup import AREA_COLOR, KILL_COLOR, PageRenderer, Where
from deckbar_daemon.poe.leveling.search import gem_search
from deckbar_daemon.poe.leveling.terms import Options, Page
from deckbar_daemon.poe.leveling.tracker import Tracker

POE1_EXE = rb"Z:\home\x\.local\share\Steam\steamapps\common\Path of Exile\PathOfExileSteam.exe" + b"\0--x\0"
POE2_EXE = rb"Z:\games\Path of Exile 2\PathOfExileSteam.exe" + b"\0"
ZONE = '2026/11/18 20:49:39 4433661 1186a803 [DEBUG Client 308] Generating level 2 area "1_1_2" with seed 27'
LEVEL = "2026/11/18 20:52:28 4602289 cffb06be [INFO Client 308] : Hero (Marauder) is now level 3"


def leveling(tmp_path: Path, state: Path | None = None, edition: Edition = POE1_LEVELING) -> Leveling:
    store = SettingsStore(tmp_path / f"{edition.game.id}.leveling.yaml", edition.settings)
    return Leveling(store, state or tmp_path / "leveling.json", edition)


def build(char_class: str, *gems: tuple[str, bool]) -> pob.PobBuild:
    group = pob.GemGroup(gems=[pob.Gem(name=name, support=support) for name, support in gems])
    return pob.PobBuild(char_class=char_class, skill_sets=[pob.SkillSet(groups=[group])])


# ---------------------------------------------------------------- Spiel und Client.txt
def test_find_game_like_proton_starts_it(tmp_path):
    """Unter Proton: Prozess „Main“, Laufwerk S:, Arbeitsordner = Installationsordner (so am 18.11. gesehen)."""
    proc = tmp_path / "proc"
    install = tmp_path / "steamapps/common/Path of Exile"
    install.mkdir(parents=True)
    starters = {
        "10": b"c:\\windows\\system32\\steam.exe\0" + str(install).encode() + b"/PathOfExileSteam.exe\0",
        "11": b"python3\0proton\0waitforexitandrun\0" + str(install).encode() + b"/PathOfExileSteam.exe\0",
        "12": rb"S:\steamapps\common\Path of Exile\PathOfExileSteam.exe" + b"\0--nopatch\0\0",
    }
    for pid, cmdline in starters.items():
        (proc / pid).mkdir(parents=True)
        (proc / pid / "comm").write_text("Main\n")
        (proc / pid / "cmdline").write_bytes(cmdline)
    (proc / "12" / "cwd").symlink_to(install)
    assert POE1.find(proc) == RunningGame(install) and POE2.find(proc) is None
    assert POE1.is_game(POE1_EXE) and not POE2.is_game(POE1_EXE) and POE2.is_game(POE2_EXE)
    assert not POE1.is_game(rb"Z:\Path of Exile\launcher.exe")
    assert linux_path(PureWindowsPath(r"Z:\a\b")) == Path("/a/b")


def test_steam_libraries(tmp_path):
    steam = tmp_path / ".local/share/Steam/steamapps"
    steam.mkdir(parents=True)
    (steam / "libraryfolders.vdf").write_text(f'"0" {{ "path" "{tmp_path}/lib" }}')
    logs = tmp_path / "lib/steamapps/common/Path of Exile 2/logs"
    logs.mkdir(parents=True)
    (logs / "Client.txt").write_text("")
    assert steam_libraries(tmp_path) == [tmp_path / "lib"]
    assert POE2.steam_client_txt(tmp_path) == logs / "Client.txt" and POE1.steam_client_txt(tmp_path) is None


def test_parse_lines():
    assert parse_line(ZONE) == ZoneEntered("1_1_2", 2)
    assert parse_line(LEVEL) == LevelUp("Hero", "Marauder", 3)
    assert parse_line("[INFO Client 308] Hero: is now level 3 (chat)") is None


def test_client_log_reads_only_new_complete_lines(tmp_path):
    path = tmp_path / "Client.txt"
    path.write_text(f"{LEVEL}\n{ZONE}\nfoo\n")
    log = ClientLog(path)
    assert log.open() == [LevelUp("Hero", "Marauder", 3, live=False), ZoneEntered("1_1_2", 2, live=False)]
    with path.open("a") as f:
        f.write(ZONE.replace("1_1_2", "1_1_3"))  # noch ohne Zeilenende
    assert log.read_new() == []
    with path.open("a") as f:
        f.write("\n")
    assert log.read_new() == [ZoneEntered("1_1_3", 2)]
    path.write_text(f"{ZONE}\n")  # Spiel hat die Datei neu angelegt
    assert log.read_new() == [ZoneEntered("1_1_2", 2)]


# ---------------------------------------------------------------- Guide
def test_build_gems_become_rewards_and_purchases():
    guide = GuideBuilder(load("poe1"), Options(), build("witch", ("frostblink", False), ("added fire damage", True)),
                         {}).build(default_guide("poe1"))
    lines = [line for page in guide.pages for line in page.lines]
    assert any("take:" in line and "frostblink" in line for line in lines) or "buy gem: frostblink" in lines
    assert any(line.startswith("buy gem: added fire damage support") for line in lines)
    assert guide.gems_left == []
    plain = GuideBuilder(load("poe1"), Options(), None, {}).build(default_guide("poe1"))
    assert not any("take:" in line for page in plain.pages for line in page.lines)


def test_league_start_and_bandit_conditions():
    pages = [Page(["a areaid1_1_2"], ["league-start", "yes"]), Page(["b areaid1_1_3"], ["bandit", ["alira"]])]
    assert [p.applies(Options()) for p in pages] == [False, False]
    assert [p.applies(Options(league_start=True, bandit="alira")) for p in pages] == [True, True]


def test_tracker_advances_on_target_zone_after_grace():
    now = [100.0]
    pages = [Page(["kill hillock", "enter areaid1_1_town ;; town"]), Page(["enter areaid1_1_2"]),
             Page(["enter areaid1_1_3"])]
    t = Tracker(pages, Options(), clock=lambda: now[0])
    assert t.target_area == "1_1_town" and t.lines[-1] == "enter areaid1_1_town"
    assert not t.entered("1_1_2") and t.entered("1_1_town") and t.progress == 1
    assert not t.entered("1_1_2")  # zu kurz nach dem letzten Schritt
    now[0] += 3
    assert t.entered("1_1_2") and t.progress == 2 and not t.next()
    assert t.back() and t.progress == 1
    t.reset()
    assert t.skip_to("1_1_3") and t.progress == 2 and not t.skip_to("1_1_9")


def test_render_colors_and_device_markup():
    lines = ["kill hillock", "(img:waypoint) to areaid1_2_town", "(hint)__ (color:0077FF)fireball"]
    out = PageRenderer(load("poe1"), Options(), set()).render(lines, Where(act=1))
    kill, area = out.lines[0].segments[1], out.lines[1].segments[-1]
    assert (kill.text, kill.color) == ("hillock", KILL_COLOR)
    assert area.color == AREA_COLOR and area.text.startswith("A2 | ")
    assert [line.bullet for line in out.lines] == ["step", "step", "hint"]
    assert device_line(out.lines[1]).startswith(f"• {guide_icon('waypoint')} to #FEC076 A2 | ")
    buy = PageRenderer(load("poe1"), Options(), set()).render(["talk", "buy gem: frostblink", "go"], Where())
    assert [s.text for s in buy.lines[1].segments] == ["buy gems: ", "frostblink"] and buy.buy_gems == ["frostblink"]


def test_pob_code_and_pobbin():
    xml = ('<PathOfBuilding><Build className="Witch" bandit="Alira"/><Tree><Spec ascendClassId="2"/></Tree>'
           '<Skills><SkillSet title="^xFF0000Early"><Skill label="main"><Gem nameSpec="Vaal Fireball"/>'
           '<Gem nameSpec="Added Fire Damage" gemId="Metadata/Items/Gems/SupportGemAddedFire"'
           ' skillId="SupportAddedFireDamage"/></Skill></SkillSet></Skills></PathOfBuilding>')
    code = base64.urlsafe_b64encode(zlib.compress(xml.encode())).decode()
    b = pob.parse(pob.decode(code), set(load("poe1").gems))
    assert (b.char_class, b.ascendancies, b.bandit) == ("witch", ["elementalist"], "alira")
    assert b.skill_sets[0].title == "early"
    assert [g.key for g in b.skill_sets[0].groups[0].gems] == ["fireball", "added fire damage support"]
    assert pob.is_pobbin("https://pobb.in/AbC-12") and pob.pobbin_raw_url("pobb.in/x") == "https://pobb.in/x/raw"
    try:
        pob.decode("kein code")
    except pob.PobError:
        pass
    else:
        raise AssertionError("ungültiger Code muss PobError werfen")


def test_experience_and_vendor_search():
    assert experience(10, 10).text() == "100 %" and experience(10, 30).percent < 50
    assert experience(10, 30, in_town=True).percent == 100
    xp = experience(32, 20)
    assert (xp.low, xp.high) == (27, 37)
    chunks = gem_search([f"gem number {i}" for i in range(40)], load("poe1"))
    assert len(chunks) > 1 and all(len(c) <= 250 and c.startswith("^(") for c in chunks)


async def test_session_reads_last_state_without_game(tmp_path):
    from nexcore import EventBus

    from deckbar_daemon.core.topics import POE_LOG
    from deckbar_daemon.poe.session import PoeSession

    path = tmp_path / "Client.txt"
    path.write_text(f"{LEVEL}\n{ZONE}\n")
    bus = EventBus()
    seen = []
    bus.on(POE_LOG, seen.append)
    session = PoeSession(bus, POE1, lambda: str(path))
    await session._follow()
    assert session.zone == ZoneEntered("1_1_2", 2, live=False) and "Hero" in session.levels
    assert [m.event for m in seen] == [LevelUp("Hero", "Marauder", 3, live=False), session.zone]


# ---------------------------------------------------------------- Abgleich mit Exile-UI (Prüfung 18.11.)
def test_only_game_lines_count():
    assert parse_line("2026/11/18 1 a [INFO Client 308] @From Joe: Hero (Witch) is now level 90") is None
    assert parse_line("2026/11/18 1 a [INFO Client 308] Connected to ams.login.pathofexile.com in 34ms.") \
        == LoginScreen()
    assert parse_line("2026/11/18 1 a [INFO Client 308] Async connecting to ams.login.pathofexile.com") is None
    assert parse_line("2026/11/18 1 a [INFO Client 308] : Hero is a level 84 Berserker in the Standard league.") \
        == LevelUp("Hero", "Berserker", 84)


def test_act_first_match_and_sticky(tmp_path):
    assert load("poe1").act_of("Labyrinth_Airlock") == 3  # steht in Akt 3, 4, 7 und 10; das Original nimmt den ersten
    lv = leveling(tmp_path)
    lv.on_zone(ZoneEntered("1_3_town", 30, live=False))
    lv.on_zone(ZoneEntered("HideoutForest", 60, live=False))
    assert lv.act == 3 and lv.device()["head"].startswith("A3")
    lv.on_login()
    assert lv.zone is None and lv.act == 3


def test_party_level_ups_do_not_count_and_new_character_is_tracked(tmp_path):
    lv = leveling(tmp_path)
    lv.on_level(LevelUp("Mate", "Ranger", 40))
    assert lv.level() is None and lv.character == ""  # Mitspieler: lieber keine Stufe als eine falsche
    lv.command("next")
    lv.on_zone(ZoneEntered("1_1_1", 1))
    lv.on_level(LevelUp("Neu", "Witch", 2))
    assert lv.character == "Neu" and lv.level().level == 2
    assert lv.tracker.progress == 1  # Stand ohne Charakter gehört jetzt „Neu“
    lv.on_level(LevelUp("Mate", "Ranger", 41))
    assert lv.character == "Neu"


def test_switch_to_known_character_and_old_state_file(tmp_path):
    state = tmp_path / "leveling.json"
    state.write_text('{"progress": 2}')  # Format vom 18.11. (ein Fortschritt für alle)
    lv = leveling(tmp_path, state)
    assert lv.tracker.progress == 2
    lv.select("Main")
    lv.select("Twink")
    assert lv.tracker.progress == 0
    lv.command("next")
    lv.on_level(LevelUp("Main", "Witch", 30, live=False))  # Main steigt auf: man spielt Main
    assert lv.character == "Main" and lv.tracker.progress == 2


def test_experience_shows_levels_outside_safe_zone():
    assert experience(10, 16).text() == "34 % (+3)" and experience(10, 4).text() == "34 % (-3)"


# ---------------------------------------------------------------- PoE 2
def test_poe2_guide_follows_zones_and_shows_recommendation(tmp_path):
    lv = leveling(tmp_path, edition=POE2_LEVELING)
    lv.store.save(lv.settings.model_copy(update={"level_hints": True}))
    lv.on_zone(ZoneEntered("G1_1", 1))
    lv.on_level(LevelUp("Neu", "Warrior", 2))  # Startzone: der eigene Charakter
    assert lv.character == "Neu"
    lv.on_zone(ZoneEntered("G1_town", 15))  # im Log steht das G groß
    lv.tracker.last_manual = float("-inf")
    assert lv.tracker.progress == 1
    lv.on_zone(ZoneEntered("G1_5", 5))
    assert lv.device()["head"] == "A1 · Lv 2 · Soll 2 | 4 · XP 100 %"
    assert lv.data.act_of("G3_99") == 3 and lv.data.act_name(7) == "Epilog"  # Nebenzone, die nicht in der Liste steht


def test_poe2_every_page_renders_without_leftover_markup():
    """Jede Farbe, jedes Symbol und jede Zone des Guides ist bekannt (fällt nach einem Daten-Update auf)."""
    data = load("poe2")
    for league_start in (True, False):
        options = Options(league_start=league_start)
        tracker = Tracker([Page.from_raw(raw) for raw in default_guide("poe2")], options)
        renderer = PageRenderer(data, options, set(layouts("poe2")))
        while True:
            for line in renderer.render(tracker.lines, Where()).lines:
                text = device_line(line)
                assert not any(rest in text for rest in ("areaid", "(img", "(color", "(quest:", "(hint)")), text
                assert all(guide_icon(s.image) for s in line.segments if s.image), line
                assert all(len(s.color) == 6 for s in line.segments), line
            if not tracker.next():
                break


def test_poe2_import_takes_guides_but_no_builds(tmp_path):
    lv = leveling(tmp_path, edition=POE2_LEVELING)
    with pytest.raises(pob.PobError, match="eigener Guide"):
        lv.import_code("eNrtabc")
    assert lv.import_code('[[["enter areaidg1_2"]]]') == "guide" and lv.view()["steps"] == 1
    assert lv.view()["builds"] is False and lv.view()["gems_left"] == []


def test_poe2_experience_has_no_safe_zone_below():
    assert experience(20, 20, rules=POE2_XP).percent == 100 and experience(20, 24, rules=POE2_XP).percent == 100
    below = experience(20, 17, rules=POE2_XP)
    assert below.low == 20 and below.beyond == -3 and below.percent < 100
    assert experience(20, 17).percent == 100  # PoE 1: noch in der sicheren Zone
