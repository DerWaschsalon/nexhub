# Persönliche Drops: Umsetzungsplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Persönliche Dungeon-Drops aller Gruppenmitglieder gelangen vom Mitschnitt über den NexLog in den Hub und erscheinen auf der Loot-Seite als Dropraten je Boss und als Liste je Spieler, mit Namen, Symbol und Seltenheit.

**Architecture:** Ein Patch an A2Tools ergänzt den Besitzernamen im Drop; `deckbar-capture` schickt Drops als Feed `drop`; der Daemon legt sie als neues NexLog-Feld `drops` bei; der Hub ordnet sie über Monster-ID und Kampfzeit den Bossen zu, zählt doppelte Uploads einmal, holt Gegenstandsdaten aus der offiziellen Datenbank und zeigt alles auf `/hub/beute`.

**Tech Stack:** Rust (A2Tools-Kern, deckbar-capture), Python (Daemon, nexproto, FastAPI/SQLAlchemy/Alembic), SvelteKit.

**Spec:** `docs/superpowers/specs/2026-11-28-loot-drops-design.md`

## Global Constraints

- Nur Drops mit Besitzer `You` oder `Party`; `Other` nie.
- NexLog: `drops: list[Drop] | None = Field(None, max_length=2000)`, `Drop`: `t_ms: int`, `mob: int`, `item_id: int`, `count: int ≥ 1`, `owner: str ≤ 64`. `None` = nicht mitgeschrieben, `[]` = nichts gedroppt. Kein neues `version`.
- Ausrollen: erst Hub, dann NexBoards.
- Dropraten wie `loot/table.py`: unter `MIN_KILLS` (20) nur Zählung, sonst „1 zu N“ mit Wilson-Band.
- Doppelte Uploads: gleicher Kill = gleicher `mob`, gleicher Dungeon, Kampfende ± 30 s, mindestens ein gemeinsamer Spieler. Je Kill zählt ein Upload (der mit den meisten Drops).
- Gegenstandsdaten nur aus `https://api-goats.plaync.com/aion2/v2.0/dict/search/item` (Felder `id`, `name`, `image`, `grade`, `categoryName`), nie im Anfragepfad, mit Zeitlimit.
- Seltenheiten (`grade`-IDs der API): Common < Rare < Legend < Unique < Epic. „Selten und besser“ = ab `Rare`. Anzeigenamen kommen aus der API (`/game/item/grade`).
- Commits mit `301618926+Navonex@users.noreply.github.com`, Trailer `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`; nichts über Spielhelfer in Code oder Texten.

## Review Focus

1. Drop ohne bekannte Quelle (`mob` None, Spawn nicht gesehen): fällt weg, kein Fehler. Test in Task 1.
2. Spieler mit maskiertem oder fehlendem Namen: Drop bleibt mit dem, was bekannt ist (eigener Charakter über das Profil), wird nie einem Falschen zugeordnet. Test in Task 1.
3. Drop vor Kampfbeginn oder lange nach Kampfende desselben Bosses (Trash mit gleicher Monster-ID auf dem Weg): nur Fenster Kampfbeginn bis Ende + 60 s zählt. Test in Task 4.
4. Zwei Uploads desselben Kills mit unterschiedlich vielen Drops: einer zählt, der vollständigere. Test in Task 6.
5. Gegenstands-API nicht erreichbar oder liefert Unsinn: Seite zeigt Nummer, keine 500. Test in Task 5.

---

### Task 1: Besitzername im Drop und Feed `drop` im Mitschnitt

**Files:**
- Create: `nexboard/capture/patches/a2tools-drop-owner.patch` (A2Tools v2.1.6, `src-tauri/src/capture/loot.rs` und `src-tauri/src/combat/data_storage.rs`)
- Modify: `nexboard/capture/src/feed.rs` (neues Ereignis, Doku-Kopf)
- Test: Rust-Tests in `nexboard/capture/src/feed.rs`

**Interfaces:**
- Produces (Patch): `DropSeen.owner_name: Option<String>` — Name aus `party_members` mit `dbid == owner`, sonst `None`.
- Produces (Feed): `fn drop_event(d: &DropSeen, at: i64, dungeon: i32, you: Option<&str>) -> Option<Value>` → `{"tMs", "dungeon", "mob", "itemId", "count", "owner"}`; `None` bei `Owner::Other`, `mob` None oder Besitzername unbekannt. `owner` bei `Owner::You` ohne `owner_name` = `you`.
- Stdout: `{"type":"plugin_feed","event":"drop","at":ms,"data":{…}}`, gelesen aus `storage.loot_since(seq)`, nur `LootEvent::Drops`.

- [ ] **Step 1: Patch schreiben**, im Submodul anwenden (`git -C capture/a2tools apply ../patches/a2tools-drop-owner.patch`), `cargo build --release` grün.
- [ ] **Step 2: Failing tests** in `feed.rs`:
  - `drop_event_nimmt_nur_eigene_und_gruppe`: `Owner::Other` → None; `Owner::Party` mit `owner_name: Some("Morgan")` → `owner == "Morgan"`.
  - `drop_event_eigener_name_aus_dem_profil`: `Owner::You`, `owner_name: None`, `you: Some("Navonex")` → `owner == "Navonex"`; `you: None` → None.
  - `drop_event_ohne_quelle_faellt_weg`: `mob: None` → None.
- [ ] **Step 3:** `cargo test` → die drei rot.
- [ ] **Step 4:** `drop_event` und Abruf in `Feed::poll` (`loot_seq`, `you` = `storage.local_profile().name`) umsetzen.
- [ ] **Step 5:** `cargo test` → alle grün (bisher 18 + 3).
- [ ] **Step 6: Commit** `capture: Drops mit Besitzer als Feed drop (claude-navonex)`.

### Task 2: Format `drops` im NexLog

**Files:**
- Modify: `proto/nexproto/nexlog.py` (Modell `Drop`, Feld `drops`, Doku-Kopf), Test: `proto/tests/test_nexlog.py`

**Interfaces:** Produces `nexproto.Drop` und `NexLog.drops` wie in Global Constraints.

- [ ] **Step 1: Failing tests**: `test_drops_feld_optional` (ohne Feld → `None`; `[]` bleibt `[]`), `test_drop_grenzen` (`count=0` und `owner` mit 65 Zeichen → ValidationError; 2001 Drops → ValidationError).
- [ ] **Step 2:** `cd proto && uv run pytest -q` → rot. **Step 3:** umsetzen. **Step 4:** grün.
- [ ] **Step 5: Commit** `nexproto: NexLog-Feld drops (persönliche Drops)`.

### Task 3: Daemon legt Drops in den NexLog

**Files:**
- Modify: `nexboard/daemon/deckbar_daemon/hub.py` (`drop_row`, `Hub.drops`, `build_nexlog(..., drops=)`), `nexboard/daemon/deckbar_daemon/app.py` (zweiter `FeedBuffer("drop", drop_row)`)
- Test: `nexboard/daemon/tests/test_hub.py`

**Interfaces:**
- Consumes: Feed `drop` aus Task 1, `nexproto.Drop` aus Task 2.
- Produces: `def drop_row(event: dict, at_ms: int) -> dict | None` → `{"t_ms", "mob", "item_id", "count", "owner"}`; `Hub.drops: Callable[[int, int], list[dict] | None]` wie `Hub.loot` (None, wenn die Quelle nicht der eigene Mitschnitt ist); Zeitraum wie Beute (`run.end_ms + LOOT_GRACE_MS`).

- [ ] **Step 1: Failing tests**: `test_drop_row` (gültig → Zeile; fehlendes `itemId` oder `owner` leer → None), `test_run_nimmt_drops_mit` (Muster `test_run_wird_als_nexlog_hochgeladen`: `hub.drops` liefert zwei Drops, entpackter NexLog hat `drops` mit beiden; `hub.drops` None → Feld None).
- [ ] **Step 2–4:** rot, umsetzen, grün (`uv run pytest -q`, bisher 304 + neue).
- [ ] **Step 5: Commit** `NexBoard: persönliche Drops im NexLog (claude-navonex)`.

### Task 4: Hub ordnet Drops den Bossen zu

**Files:**
- Modify: `hub/api/nexhub_api/modules/logs/analysis.py` (`_assign_drops`, `drops_tracked`, Konstante `DROP_GRACE_MS = 60_000`), Test: `hub/api/tests/test_loot.py`

**Interfaces:** Produces in `summary["bosses"][i]`: `"drops": [{"item_id", "count", "owner"}]`; in `summary`: `"drops_tracked": bool`.

- [ ] **Step 1: Failing tests**: `test_drop_gehoert_zum_boss_mit_gleicher_monster_id` (Drop mit `mob` von Boss 1 im Kampf → bei Boss 1; Drop mit fremdem `mob` → nirgends), `test_drop_ausserhalb_des_fensters_zaehlt_nicht` (gleicher `mob`, 70 s nach Kampfende → nirgends; 5 s vor Kampfbeginn → nirgends), `test_ohne_drops_feld_nicht_mitgeschrieben` (`drops` None → `drops_tracked` False).
- [ ] **Step 2–4:** rot, umsetzen (Fenster: Kampfbeginn bis Kampfende + `DROP_GRACE_MS`, plus `LOOT_CLOCK_MS` Uhrenspiel wie bei der Würfel-Beute), grün.
- [ ] **Step 5: Commit** `Hub: persönliche Drops den Bossen zuordnen (claude-navonex)`.

### Task 5: Gegenstandsdaten aus der offiziellen Datenbank

**Files:**
- Create: `hub/api/nexhub_api/modules/loot/items.py` (Modell `Item`, `ItemFetcher`), `hub/api/nexhub_api/migrations/versions/0020_items.py`
- Modify: `hub/api/nexhub_api/modules/loot/__init__.py` (Fetcher im Hintergrund starten wie `parses/fetcher.py`)
- Test: `hub/api/tests/test_loot_items.py`

**Interfaces:**
- Produces: Tabelle `items` (`id` int PK = Gegenstands-ID, `name_de`, `name_en`, `icon`, `grade`, `category`, `fetched_at`); `async def missing_items(db) -> set[int]` (IDs aus Drops und Würfel-Beute ohne Eintrag); `ItemFetcher.run()` alle 24 h und beim Start, je fehlender ID `dict/search/item?keyword=<id>` bzw. seitenweise (Builder entscheidet, Zeitlimit 10 s, höchstens 50 IDs je Durchlauf); `GRADE_ORDER = ("Common", "Rare", "Legend", "Unique", "Epic")`.

- [ ] **Step 1: Failing tests** mit nachgebauter API (httpx MockTransport wie in `test_parses.py`): `test_fehlende_gegenstaende_werden_geholt` (zwei IDs in Drops → zwei Zeilen mit Name de/en, Symbol, Seltenheit), `test_api_kaputt_laesst_nummer` (500 oder ungültiges JSON → keine Zeile, kein Fehler), `test_schon_bekannte_werden_nicht_neu_geholt`.
- [ ] **Step 2–4:** rot, umsetzen inkl. Migration 0020, grün.
- [ ] **Step 5: Commit** `Hub: Gegenstandsdaten aus der offiziellen Datenbank (claude-navonex)`.

### Task 6: Loot-API mit persönlichen Raten und Spieler-Ansicht

**Files:**
- Modify: `hub/api/nexhub_api/modules/loot/table.py` (`personal_table`), `hub/api/nexhub_api/modules/loot/routes.py`
- Create: `hub/api/nexhub_api/modules/loot/dedupe.py` (`unique_kills`)
- Test: `hub/api/tests/test_loot.py`; danach `uv run python -m nexhub_api.web_types`

**Interfaces:**
- Produces: `def unique_kills(runs: list[RunRow]) -> list[KillRow]` (je Kill der Upload mit den meisten Drops; Gleichheit nach Global Constraints); `Item` der Antwort erweitert um `name: str | None`, `icon: str | None`, `grade: str | None`; `Boss.personal: list[Item]` neben `items` (Würfel-Beute); `GET /api/loot/players` → `[{"name", "drops"}]`; `GET /api/loot/players/{name}?before_ms=&limit=50` → `[{"t_ms", "dungeon", "boss", "item_id", "count", "name", "icon", "grade"}]`, neueste zuerst.

- [ ] **Step 1: Failing tests**: `test_persoenliche_rate_je_boss` (20 Kills, 2 mit Gegenstand → `one_in` 10), `test_doppelter_upload_zaehlt_einmal` (zwei Uploads desselben Kills, einer mit 2 Drops, einer mit 1 → Kills 1, Drops aus dem mit 2), `test_spieler_liste_und_drops` (Drops von Navonex und Morgan → beide in `/players`, `/players/Navonex` nur seine, neueste zuerst), `test_gegenstand_mit_namen` (Eintrag in `items` → Antwort hat Name/Symbol/Seltenheit; ohne → None).
- [ ] **Step 2–4:** rot, umsetzen, grün; ganze Hub-Suite (`uv run pytest -q`, bisher 212) und `ruff check` grün; Web-Typen neu erzeugen.
- [ ] **Step 5: Commit** `Hub: Loot-API mit persönlichen Dropraten und Spieler-Ansicht (claude-navonex)`.

### Task 7: Loot-Seite

**Files:**
- Modify: `hub/web/src/routes/hub/beute/+page.svelte`, `+page.ts`, `hub/web/src/modules/loot/api.ts`, `texts.ts`
- Create: `hub/web/src/modules/loot/components/ItemCell.svelte` (Symbol + Name in Seltenheitsfarbe, Nummer als Rückfall), `hub/web/src/routes/hub/beute/spieler/+page.svelte` (oder Reiter per `?ansicht=spieler`, Builder entscheidet)

**Interfaces:** Consumes Task 6 (Web-Typen). Reiter „Dropraten“ / „Spieler“; Schalter „Nur Selten und besser“ (an, Zustand in der Adresse `?alle=1`); Spieler-Auswahl voreingestellt auf den eigenen Charakter (Armory des angemeldeten Kontos), sonst den ersten.

- [ ] **Step 1:** umsetzen; Texte de/en.
- [ ] **Step 2:** `npm run check` → 0 Fehler.
- [ ] **Step 3:** Testbrowser mit nachgebauter API: Dropraten mit Symbol/Name/Seltenheit, Filter blendet Common aus, Spieler-Reiter zeigt Liste; Aufnahme hell und dunkel.
- [ ] **Step 4: Commit** `Hub: Loot-Seite mit persönlichen Drops (claude-navonex)`.

### Abschluss

- [ ] `nexboard/README.md` (Abschnitt NexHub/Beute) und Doku-Köpfe ergänzen, im Commit von Task 7.
- [ ] Push, PR gegen `main`; im PR die Reihenfolge Hub → NexBoards und den A2Tools-Patch nennen.
- [ ] Nach Rückfrage bei Navonex: Upstream-PR an A2Tools für `owner_name`, Hinweis an Fabio in Issue #69.
