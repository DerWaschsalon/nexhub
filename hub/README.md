# NexHub-Website

Website mit Discord-Login: NexBoard-Geräte koppeln, Dungeon-Runs hochladen und auswerten, ähnlich
Warcraft Logs. Läuft auf dem VPS zusammen mit dem Bot (siehe
[`infra/`](../infra/)).

**Stand:** öffentlicher Bereich, Login, Admin-Seiten für Konten und System, Kopplung von
NexBoard-Geräten, Runs hochladen und ausführlich ansehen (Modul Logs), Runs per Link öffentlich
teilen, TheWashBot steuern. Oberfläche auf Englisch und Deutsch.

## Zwei Bereiche

| Bereich | Web | API | Wer |
|---|---|---|---|
| öffentlich | `/`, `/login`, geteilte Runs `/r/<token>`, geteilte Vergleiche `/v/<token>` | `/api/public/…` | alle |
| Hub | `/hub/…` | `/api/…` | angemeldete Admins und Mitglieder |
| Admin | `/hub/admin/…` | `/api/admin/…` | nur Admins |

Die Web-Seiten leiten nur um; die eigentliche Prüfung macht die API bei jeder Anfrage.

## Aufbau

```
api/nexhub_api/
  config.py      Einstellungen aus Umgebungsvariablen
  db.py          Datenbankverbindung, Migrationen beim Start
  models.py      Tabellen des Kerns (users, sessions, devices); Änderungen nur mit Migration
  migrations/    Alembic, eine Datei pro Schema-Stand (eine Kette für Kern und Module)
  deps.py        Bausteine für Routen: DB, CurrentUser, AdminUser, CurrentDevice, …
  discord.py     Discord-OAuth2
  aion2.py       Client für Charakterdaten der AION-2-Website
  bot_client.py  Meldungen an den Bot
  logging_setup.py  Logging, Zugriffslog ohne OAuth-Code
  routes/        Routen des Kerns: auth, account, admin (Konten, System), public (Angaben zum Hub)
  module.py      Was ein Modul ist: ApiModule (Kennung, Routen, requires, Start) und Runtime
  modules/       je Modul ein Ordner mit Routen, Fachlogik und Tabellen (models.py), Kennung wie im Web:
                 logs, armory, bis, loot, schedule, devices, feedback, bot, dazu stats (Admin-Statistik)
  web_types.py   erzeugt die Typen des Webs aus den Modellen der Routen
  main.py        App zusammenbauen: Routen des Kerns und der Module, Herkunftsprüfung, Web-Seiten ausliefern
web/src/
  app.css        Design („Liquid Glass“): Farben als Variablen, Bausteine .glass .btn .chip .table .tabs
  lib/           Kern: api.ts (Anfragen), i18n.svelte.ts (Sprache), format.ts (Zahlen, Zeiten),
                 module.ts + modules.ts (Modul-Register, Menü), texts.ts, components/
  modules/       ein Ordner je Modul: logs/ (Runs), devices/ (Geräte), bot/ (TheWashBot)
  routes/        (public)/ öffentlich, hub/ mit Login, hub/admin/ nur Admins
Dockerfile       baut web/ und packt es mit der API in ein Image (Kontext: Repo-Wurzel, wegen proto/)
tools/           figure_layers.py: Ebenen je Ausrüstungsplatz zu den Klassenfiguren (nur zum Erzeugen der Bilder)
```

## Kern und Module

Die Web-Oberfläche ist ein Kern mit Modulen, ähnlich WordPress mit Plugins. Der **Kern** liefert
alles, was jede Seite braucht, genau einmal: Rahmen mit Seitenleiste und öffentlichem Kopf
(`routes/hub/+layout.svelte`, `routes/(public)/+layout.svelte`), Design (`app.css`), Login und
Rollen, Sprache EN/DE (`lib/i18n.svelte.ts`, Standard Englisch, Umschalter im Rahmen),
Formatierung (`lib/format.ts`, folgt der Sprache) und den API-Zugriff (`lib/api.ts`).

Ein **Modul** bringt nur seinen Inhalt mit, in `web/src/modules/<id>/`:

- `module.ts`: Menüeinträge (`nav`, Beschriftung als Textschlüssel, `admin: true` nur für Admins,
  `game: 'game.aion2'` für Seiten eines Spiels) und Texte (`texts`), Typ `HubModule` aus `lib/module.ts`.
  Einträge desselben Spiels zeigt die Seitenleiste als einen Eintrag („AION 2“), ihre Seiten als
  Reiter über dem Inhalt (`menu` in `lib/modules.ts`). Ein neues Spiel braucht nur `game` und einen
  Text `game.<spiel>` in `lib/texts.ts`. Jeder Eintrag der Seitenleiste ist auch eine Kachel auf der
  Übersicht (`routes/hub/+page.svelte`), ein Spiel also eine Kachel für alle seine Seiten; mit `overview: <Komponente>` zeigt die Kachel eine Vorschau, die ihre
  Daten selbst holt (z. B. `logs/components/TodayRuns.svelte`)
- `texts.ts`: `defineTexts(en, de)` – svelte-check meldet, wenn auf Deutsch ein Schlüssel fehlt;
  Schlüssel mit dem Modulnamen davor (`logs.…`)
- Typen der API: die Antworten selbst kommen erzeugt aus `lib/api-types.ts` (aus den Modellen der Routen,
  `uv run python -m nexhub_api.web_types` in `hub/api`; ein Test meldet, wenn die Datei veraltet ist). Von Hand
  steht im Modul nur, was die API als freies JSON durchreicht (Zusammenfassung eines Runs, Momentaufnahme
  eines Charakters), und ein Name, der zum Modul passt (`LootBoss` statt `Boss`)
- Komponenten mit eigenem `<style>` (Svelte begrenzt das auf die Komponente), Daten

Seiten liegen unter `web/src/routes/hub/<pfad>/` (SvelteKit verlangt sie dort) und holen Komponenten
aus dem Modul (`#modules/<id>/…`). Eigene Farben, Schriften oder Menüs bringt ein Modul nicht mit:
Was mehrere brauchen, kommt in den Kern (`app.css`, `lib/components/`).

| Modul | Menü | Seiten |
|---|---|---|
| `logs` | Runs | `hub/runs/…`, geteilt `(public)/r/<token>/…` |
| `armory` | Armory | `hub/armory/…`, geteilter Vergleich `(public)/v/<token>` – Profilansicht aus `logs` |
| `schedule` | Termine | `hub/termine/`, öffentlich `(public)/termine/`: feste Termine aus `nexproto.termine` mit Countdown und Wochenplan, `GET /api/public/termine` |
| `loot` | Beute | `hub/beute/`: Dropraten je Boss aus der Würfel-Beute der Runs (`modules/loot/table.py`, `GET /api/loot`). Beim Hochladen ordnet `analysis.summarize` jede Beute dem zuletzt besiegten Boss zu (`summary.bosses[].loot`); gezählt werden nur Runs, deren Aufnahme Beute meldet (`summary.loot_tracked`). Ab 20 Siegen „1 zu N“ mit Wilson-Band (90 %), darunter nur die Zählung. Dazu persönliche Drops, also was jeder Spieler bekam (`summary.bosses[].drops`, nur mit `summary.drops_tracked`), als Rate je Spieler-Sieg und je Spieler (`GET /api/loot/players`, `…/players/{name}`). Lädt die Gruppe denselben Kill mehrfach hoch, zählt er einmal (`dedupe.py`). Name, Symbol und Seltenheit der Gegenstände gleicht `items.py` täglich mit der offiziellen Datenbank ab (Namen nur Englisch) |
| `feedback` | Feedback | `hub/feedback/`: Wünsche der Mitglieder mit Stimmen (`modules/feedback/routes.py`, Tabellen `feedback`, `feedback_votes`). Für Mitglieder anonym, Admins sehen den Namen, setzen den Status und löschen. Höchstens 5 Einträge je Konto und Tag |
| `devices` | Geräte | `hub/geraete/` |
| `bot` | Bot (Admin) | `hub/admin/bot/…` – Texte vom Bot, bisher nur Deutsch |

## Einen Bereich hinzufügen

Beispiel „Geräte“:

1. **API:** Ordner `api/nexhub_api/modules/devices/`: `routes.py` mit
   `router = APIRouter(prefix="/api/devices")`, in `__init__.py` `MODULE = ApiModule("devices", (routes.router,))`,
   dazu eine Zeile in `modules/__init__.py` (`MODULES`). Zugriff über Parameter: `user: CurrentUser` oder
   `admin: AdminUser`. Baut das Modul auf einem anderen auf, nennt es das in `requires`; nur den Kern und diese
   Module darf es importieren (`tests/test_module_boundaries.py`). Braucht ein Modul etwas von einem, das auf
   ihm aufbaut, meldet das obere es beim Start an (`start(state, runtime)`, Beispiel: `state.armory_ids`).
2. **Tabellen:** Modelle in `modules/<id>/models.py`, dann Migration (`uv run alembic revision -m "…"` mit
   gesetzter `DATABASE_URL`, Ergebnis von Hand prüfen).
3. **Web:** Modul `web/src/modules/devices/` (`module.ts` mit Menüeintrag, `texts.ts`, `api.ts`
   mit den Typen), in `lib/modules.ts` in `MODULES` eintragen; Seite unter
   `web/src/routes/hub/geraete/`.
4. **Tests** in `api/tests/` – die Fixtures `as_user(ADMIN)` / `as_user(MEMBER)` liefern
   angemeldete Browser.

Was öffentlich sein soll, bekommt eine Route unter `/api/public/…` und eine Seite unter
`web/src/routes/(public)/`. Dort nur herausgeben, was geteilt werden darf.

## Geräte koppeln

NexBoards melden sich mit eigenem Token, nicht mit dem Discord-Login. Gekoppelt wird nach
RFC 8628 („Device Authorization Grant“, wie beim Fernseher), Code in `modules/devices/routes.py`:

1. Daemon: `POST /api/devices/pair` → geheimer `device_code`, kurzer `user_code` (`BCDF-GHJK`,
   nur Konsonanten), Link auf `/hub/geraete?code=…`. Gilt 10 Minuten, höchstens 50 offene.
2. Mensch: auf der Seite „Geräte“ bestätigen (`POST /api/devices/pair/approve`, mit Login).
3. Daemon fragt alle 5 s nach (`POST /api/devices/pair/poll`) und bekommt nach der Bestätigung
   **einmal** sein Token. Der Hub speichert nur dessen SHA-256.

Danach: `Authorization: Bearer <token>` → `CurrentDevice` in einer Route. `GET /api/devices/me`
sagt dem Gerät, wem es gehört; `DELETE /api/devices/me` koppelt es ab. Im Hub: `GET /api/devices`
(eigene), `DELETE /api/devices/{id}` (eigene, Admins jedes). Gesperrte Konten sperren ihre Geräte mit.

## Runs

Gekoppelte NexBoards laden nach jedem Run ein NexLog hoch (Format: [`proto/README.md`](../proto/README.md)),
Code in `modules/logs/routes.py`:

- `POST /api/runs` (Gerät, Body = gzip-Datei, höchstens 8 MB): prüft mit `nexproto.unpack`, legt die
  Datei unverändert unter `<HUB_DATA_DIR>/runs/<id>.nexlog.gz` ab und speichert Eckdaten plus eine
  Zusammenfassung (`analysis.py`: Bosse, Sieg, Schaden und DPS je Spieler, Namen über `names`
  aufgelöst). Dieselbe Datei vom selben Konto zählt nur einmal (`duplicate: true`).
- `GET /api/runs`, `GET /api/runs/{id}`, `GET /api/runs/{id}/nexlog`: für alle Angemeldeten.
- `DELETE /api/runs/{id}`: wer hochgeladen hat, oder ein Admin.
- Teilen: `POST /api/runs/{id}/share` erzeugt einen Link `/r/<token>` (16 Zufallsbytes),
  `DELETE …/share` zieht ihn zurück; neu teilen gibt einen neuen Link. Gleiche Rechte wie Löschen.
  Die öffentliche Ansicht (`GET /api/public/runs/{token}`, `modules/logs/shared_routes.py`) zeigt Eckdaten und
  Zusammenfassung mit Mitspielernamen, aber kein Discord-Konto und nicht die Rohdatei, und bittet
  Suchmaschinen, sie nicht aufzunehmen (`X-Robots-Tag`, `<meta name="robots">`).

- Kampf-Details: `GET /api/runs/{id}/fights/{kampf}` (geteilt: `/api/public/runs/{token}/fights/{kampf}`)
  rechnet beim Aufruf aus der abgelegten Datei (`analysis.fight_detail`): Schaden je Sekunde je
  Spieler aus den Einzeltreffern (fehlen sie, gibt es keine Kurve), Skills mit Anteil und Krit-,
  Rücken-, Perfekt- und Doppel-Quote aus der Kampfdatei, Tode.

Im Web zeigt das Modul `logs` die Runs wie Warcraft Logs/AbyssLogs: je Boss Rangliste, DPS-Verlauf,
Fähigkeiten (Krit, Min/Max/Ø, Rücken, Parade, Perfekt, Doppelt, Mehrfachtreffer, Spezialisierungen
zum Aufklappen), Zeitleiste (Opener, jeder Zauber je Fähigkeit mit Filter, Buffs auf dem Spieler und
Debuffs auf dem Boss) und Tode. Hub und geteilte Seite nutzen dieselben Komponenten
(`modules/logs/components/RunView.svelte`, `FightView.svelte`).

- Klassenfarben und -symbole wie im Meter A2Tools-DPS-Meter (GPL-3.0): `modules/logs/classes.ts`,
  Symbole in `web/static/klassen/`. Im DPS-Verlauf ist ein zweiter Spieler derselben Klasse gestrichelt.
- Skill-Symbole vom CDN des Spiels (`assets.playnccdn.com`), Zuordnung wie in A2Tools
  (`modules/logs/skillIcons.ts`, `data/skill_icons.json`).
- Namen von Fähigkeiten und Buffs je Sprache aus den Spieldaten (`modules/logs/data/`, Herkunft in
  `HERKUNFT.md`), erst bei Bedarf geladen (`names.svelte.ts`); ohne Eintrag gilt der Name aus der
  Kampfdatei.

Noch nicht: mehrere Uploads desselben Runs zusammenführen, Rohdateien nach 90 Tagen löschen.
Impressum und Datenschutzerklärung: `/impressum`, `/datenschutz` (öffentlich, verlinkt im Fuß und in
der Seitenleiste). Wer den Hub betreibt, kommt nur aus `.env` (`HUB_OPERATOR_NAME`,
`HUB_OPERATOR_ADDRESS` mit „;“ zwischen den Zeilen, `HUB_OPERATOR_EMAIL`, `HUB_HOSTER`), nie aus dem
Repo. Die Datenschutzerklärung beschreibt, was der Code tatsächlich tut – ändert sich das (neue
Cookies, Protokolle, Inhalte von fremden Servern, Löschfristen), die Seite mit ändern.

## Charakterprofile

Zu jedem Run holt der Hub die Mitspieler von der offiziellen AION-2-Website, nach dem Vorbild von
[nuriland/aion2-api](https://github.com/nuriland/aion2-api) (MIT). Code in `aion2.py` (Client),
`characters.py` (Abruf) und `modules/logs/character_routes.py`:

- Nach dem Upload eine Zeile `run_characters` je Spieler (Name über `names`, Server aus `serverId`
  je Actor der Kampfdatei). Im Hintergrund: Suche nach Name und Server, dann Profil, Ausrüstung und
  die offenen Daevanion-Bretter, auf Deutsch und Englisch (die Seite zeigt die passende Sprache),
  nacheinander mit `HUB_AION2_PAUSE` (0,3 s), etwa 14 Anfragen je Spieler. Format:
  `{"v": 2, "de": {…}, "en": {…}}`, ältere Momentaufnahmen sind ein deutsches Objekt
  (`aion2.localized`, im Web `localized`). Status `offen`, `ok`, `nicht_gefunden` (auch: Server unbekannt oder nicht Global),
  `name_maskiert`, `fehler`. Offene Zeilen holt der Hub beim Start nach.
- `GET /api/runs/{id}/characters`, `GET …/characters/{char}`; `POST …/characters/refresh` holt
  `fehler`/`nicht_gefunden` neu (Rechte wie Löschen, höchstens alle 10 Minuten). Gelungene
  Momentaufnahmen bleiben, wie sie zum Run passen.
- Werte je Gegenstand (Seelenbindung, Manasteine, Göttersteine, Fähigkeitseffekte, Arkana-Set) nur
  auf Knopfdruck: `POST …/characters/{char}/details` (alle Angemeldeten, je Spieler höchstens alle
  10 Minuten, `characters.load_details`), eine Anfrage je Gegenstand und Sprache. Geholt wird für
  genau die gespeicherten Gegenstände (die Momentaufnahme merkt sich ihre IDs); trägt der Charakter
  einen nicht mehr, antwortet NC mit 404 und er bleibt ohne Werte. Stand in `data["details"]`.
- Nur mit Login; geteilte Links zeigen keine Profile. Gespeichert wird nur, was das Profil zeigt
  (etwa 150 KB je Spieler in zwei Sprachen, davon das meiste die Knoten der Daevanion-Bretter, mit
  Werten je Gegenstand gut das Doppelte), gelöscht mit dem Run.
- Nur Global-Server (NA, EU, SA, Asien); den Shard verrät die Server-ID (2302 = EU). Taiwan und
  Korea haben eigene Seiten.
- Web: Modul `logs`, Seite `hub/runs/<id>/spieler/<char>`, Namen in der Run-Übersicht verlinken
  dorthin. Bilder direkt von NCSOFT ohne Herkunftsadresse; das Daevanion-Brett nutzt die Kacheln der
  offiziellen Charakterseite, ebenso die Symbole der Werte und Titel (Pfade in `modules/logs/assets.ts`).
  Ansicht in `CharacterProfile.svelte` mit `ItemCard`, `StatPanel`, `SkillGrid`, `DaevanionBoard`;
  den Kopf teilen sich Profil und Armory (`CharacterHeader.svelte`).
- Tests gegen eine nachgebaute Seite (`tests/fake_nc.py`, nur erfundene Daten). Format gegen die
  echte Seite: `AION2_LIVE=1 AION2_NAME=<Charakter> AION2_SERVER=<Server-ID> uv run pytest -q tests/test_aion2.py -k echte`.

## Armory

Mitglieder tragen ihre Charaktere ein, alle Angemeldeten sehen alle. Code in `armory.py` (Abruf,
täglicher Lauf) und `modules/armory/routes.py`. Abruf und Speicherformat sind dieselben wie
bei den Charakterprofilen oben: `models.Snapshot` (gemeinsame Spalten von `run_characters` und
`characters`), `characters.fill` (Abruf und Fehlerbehandlung) und die Typen aus `modules/logs`.

Die Ansicht ist die des Spiels (`CharacterSheet.svelte`): links Skills (`SkillGrid`), in der Mitte
„Werte“ (`StatInfo`) mit den Reitern Hauptwerte (Werte-Kreis `StatWheel`, Lage in `stats.ts`, und die
zusammengezählten Effekte `StatTotals`), Nebenwerte und Fortschritt (`Progression`: Titel,
Daevanion-Ringe, ein Klick öffnet das Brett, Arkana), rechts die Ausrüstungsspalte (`EquipmentPanel`,
Reihenfolge `GAME_ORDER` in `slots.ts`). Ein Klick auf einen Gegenstand öffnet `ItemTooltip`:
Grundwerte, Durchbruch (`exceed` in `mainStats`), Seelenbindungsrate (`soulBindRate`) mit Rolls,
Manasteine, Gottstein, Skills und das Set. Seltenheitsfarben wie im Spiel in `grades.ts`.

- Eintragen über die Suche der AION-2-Website (`GET /api/armory/search?name=…&region=eu`, Name und
  Region genügen), dann `POST /api/armory` mit dem Treffer. Jeder Charakter gehört höchstens einem
  Konto, höchstens 20 je Konto. Mit bekannter Charakter-ID entfällt beim Abruf die Suche.
- Immer mit Werten je Gegenstand (`fill(…, items=True)`): rund 64 Anfragen je Charakter, ein Abruf
  dauert etwa eine Minute.
- Neu abgerufen wird stündlich geprüft alles, dessen letzter Abruf älter als einen Tag ist (oder
  das ein Neustart auf `offen` stehen ließ), und per `POST /api/armory/{id}/refresh` (alle
  Angemeldeten, höchstens alle 10 Minuten). Schlägt ein Abruf fehl, bleibt der letzte Stand sichtbar.
- Verlauf: `character_days`, je Charakter und Tag Kampfkraft und Item-Level des letzten Abrufs;
  die volle Momentaufnahme nur im aktuellen Stand.
- Austragen: wer eingetragen hat oder ein Admin. Ein Mitspieler im Run, der auch in der Armory
  steht, bekommt `armory_id` und auf seiner Profilseite einen Link dorthin.
- Die Klasse kommt als Klassenname von der Website (`class_name`); Farbe und Symbol leitet das Web
  über `classFromName` aus `modules/logs/classes.ts` ab, damit die Klassentabelle nur dort steht.
- Die Suche filtert auf Wunsch nach Klasse (`&cls=ranger`). Das macht schon die Website über ihre
  `pcId` (Klasse × Geschlecht × Rasse); die Tabelle dazu holt `NC.classes` einmal. Jeder Treffer
  nennt seine Klasse. Die Suchmaske ist eine Komponente (`CharacterSearch.svelte`) für Eintragen
  und Vergleich.
- Vergleich (`hub/armory/vergleich?links=<id>&rechts=<Server-ID>/<Name>`): links ein Charakter aus
  der Armory, rechts ein beliebiger, den `GET /api/armory/live?server_id=…&name=…` jetzt von der
  Website holt und **nicht speichert**. Kampfkraft, Werte samt zusammengezählter Effekte, Ausrüstung
  und Arkana je Platz mit allem, was darauf ist (`compareItems` in `modules/armory/compare.ts`:
  Grundwerte samt Verzauberung, Seelenbindung, Manasteine zusammengezählt, verstärkte Skills, Set),
  und Skills mit Unterschied aus Sicht des linken Charakters, dazu beide Daevanion-Bretter mit derselben Auswahl;
  rot umrandet ist, was der andere schon offen hat. Die Adresse zeigt Angemeldeten denselben Vergleich.
- Teilen ohne Login: `POST /api/armory/compare/share` (`left`, `server_id`, `name`) speichert nur das
  Paar (`models.Comparison`) und gibt einen Link `/v/<token>`; derselbe Vergleich vom selben Konto
  gibt denselben Link. `DELETE /api/armory/compare/share/{token}` zieht ihn zurück (wer geteilt hat
  oder ein Admin), Austragen des Armory-Charakters ebenso. `GET /api/public/vergleich/{token}`
  liefert links die Momentaufnahme ohne Besitzer, rechts holt es live (`fetch_live`, wie
  `/api/armory/live`); fehlt der rechte, steht `right_error` da und links trotzdem.
  Kasten mit Link, Kopieren und Zurückziehen: `lib/components/ShareLink.svelte`, wie bei Runs.
- Zuerst verbessern (`ratgeber.py`, Feld `hints` in `GET /api/armory/{id}` je Sprache; die Armory
  zeigt sie derzeit nicht an): leere
  Manastein-Sockel, Gewinn bis zur höchsten Verzauberung (`detail.gain`), bei Schadensklassen
  Manasteine und Nebenwerte ohne Schaden (LP, Verteidigung, Blocken, Ausweichen …, erkannt an der
  Kennung `id` der Werte, die es ab diesem Stand gibt) und Arkana-Sets ohne Bonus. Ohne Vergleich mit
  anderen, Reihenfolge von schnell erledigt bis teuer. Alte Stände ohne `id` zeigen erst nach dem
  nächsten Abruf alles.
- Skill-Stufen zeigt das Profil so, wie NC sie schickt: die Stufe in der Skill-Liste enthält die Boni
  aus Daevanion und Ausrüstung schon (wie im Spiel und auf shugo.gg, höchstens 20). Früher wurden sie
  noch einmal aufaddiert (bis 29 statt 20), das ist entfernt.
- BiS-Listen (Vorbild archon.gg), Modul `modules/bis`, Seite `/hub/bis`, API `GET /api/bis` und
  `GET /api/bis/{cls}?lang=de&tier=Hard`:
  - **Sammler** (`bis/collector.py`, Takt alle 5 Minuten, 4 Spieler je Takt): Ist die Warteschlange
    (`bis_queue`) leer, kommen je Klasse 200 Namen aus dem neuesten Raid mit genug Einträgen bei Abyss Logs
    hinein (`abysslogs.top_players`, Hard zuerst, mit Normal aufgefüllt). Je Takt die besten offenen Namen
    über alle Klassen: Server über die NC-Suche, Ausrüstung mit Werten und Skills in beiden Sprachen über
    `NC.gear` (rund 50 Anfragen, gut eine Minute je Spieler). Ein Durchlauf dauert rund anderthalb Tage.
    Anlauf (erster Start, Klasse unter 150 Spielern): 5 Spieler gleichzeitig ohne Pause, rund 3 Anfragen je
    Sekunde an NC, der Bestand ist nach etwa 8 Stunden voll.
  - **Bestand** (`bis_samples`): höchstens 200 je Klasse, jeder Spieler einmal (SHA-256 aus Server und
    Charakter-ID, kein Name); ein Neuer ersetzt bei vollem Bestand den ältesten. Daraus rechnen die
    BiS-Listen und die Zählung für die Bewertung, Armory und BiS-Listen sehen also dieselben Spieler.
  - **Auswertung** (`bis/stats.py`, rein): je Platz der typische Gegenstand im Format der Armory
    (häufigster Gegenstand, Median der Verzauberung, Zusatzwerte mit Median, häufige Manasteine,
    Göttersteine, Skills), dazu der Anteil je Zeile im Format von `rating.py` und die drei häufigsten
    Gegenstände; Skills und Stigmen mit Anteil und Median der Stufe. Unter 10 % fällt weg.
  - **Web**: dieselben Bausteine wie das Profil (`EquipmentPanel`, `ItemTooltip` mit `lines`,
    `SkillGrid` mit `share`).
- Einen Build-Check gegen die Top-Spieler (Rangliste von Abyss Logs) gab es bis November 2026; Migration
  0010 entfernt seine Tabelle `build_checks`, der Code steht in der Git-Historie (Stand `bb2a01a`).
- Bewertung der Ausrüstung (Vorbild kisk.app/scoring), Feld `ratings` in `GET /api/armory/{id}` je Sprache:
  - **Zählung** (`census.py`, einmal je Stunde je Klasse, die in der Armory vorkommt): zählt den Bestand
    der BiS-Listen (unten), ab 10 Spielern. Gespeichert in `class_census` nur je Platz, wie viele welche
    Zeile der Seelenbindung tragen, und der größte Wert je Zeile; keine Namen.
  - **Würfeltabellen** (`metabot.py`, Tabelle `item_rolls`): Bereich und Chance je Zeile und die
    Skill-Optionen je Klasse von MetaBot.GG, englisch und deutsch (`/de_DE/`, gleiche Reihenfolge), je
    Gegenstand einmal pro Woche, 3 s Pause zwischen Seiten. MetaBot erlaubt das mit Link auf die Seite
    (Nutzungsbedingungen, „Data Usage & Attribution“): das Gegenstandsfenster verlinkt sie.
  - **Rechnung** (`rating.py`, rein): Punkte einer Zeile = Anteil der Top-Spieler × Wert ÷ größter Wert
    des Platzes, Note = Summe ÷ bestes Stück des Platzes (die häufigsten Werte und Skills, so viele wie ein
    Teil der Top-Spieler dort meist trägt, also für jedes Teil des Platzes gleich), Bänder wie bei kisk
    (BiS ab 90, S+ ab 55 …).
  - **Upgrade-Plan** (`upgrades.py`, rein; `GET /api/armory/{id}/upgrades?goal=S%2B&lang=de`): Ziel ist S+ (oder
    BiS). Je Teil die höchstens drei Zeilen, die im Mittel die wenigsten Versuche bis zur Zielnote brauchen;
    ein Ziel zählt nur, wenn es schon beim schlechtesten Wurf seinen Anteil bringt. Jedes Teil steht in genau
    einer Gruppe: würfeln (`cards`, sortiert nach Punkten je Versuch), nur noch binden, schon dort, nicht
    erreichbar, Arkana. Die Chance pro Versuch kommt aus MetaBot; wie oft ein Wurf ein Skill wird, ist
    geschätzt (Anteil der Skill-Zeilen bei den Top-Spielern). Werte aus dem Durchbruch schickt NC nicht.
  - **Web**: Note je Platz (`EquipmentPanel`), Rolls mit Höchstwert und Anteil und „Weg zu Best in Slot“
    im Gegenstandsfenster (`modules/logs/rating.ts`, `UpgradeSteps`, `RatingBadge`).
- Profil (Armory, Mitspieler eines Runs) und BiS-Listen teilen sich das Charakterfenster `CharacterLayout`
  wie im Spiel: links die Spalte Waffen und Rüstung (`slots.LEFT`, darunter Flügel und Haustier), in der Mitte
  die Figur der Klasse (`ClassFigure`, Bilder in `web/static/klassen/figur/`), rechts der Schmuck
  (`slots.RIGHT`), daneben das Fenster des gewählten Gegenstands; darunter nebeneinander „Stat Info“ und
  Skills (BiS: Skills und Arkana). Jede Körperstelle der Figur gehört zu einem Platz
  (`modules/logs/data/figureZones.ts`, Rechtecke in Prozent des Bildes, Ringe an den Fingern, die Waffe als
  ein Block): Zeigen oder Tastaturfokus wählt Stelle und Platz gemeinsam, ein Klick öffnet den Gegenstand
  als Dialog, wenn das Detailfenster ausgeblendet ist.
- Zahlen: Jede gekürzte Zahl („38,4K“) zeigt ihren exakten Wert im Tooltip, über `lib/components/Num.svelte`.
  Gekürzt wird nur dort, nie von Hand mit `formatCompact` im Markup (Achsen von Diagrammen ausgenommen).
- Diagramme: Linien zeichnet nur `lib/components/LineChart.svelte` (Rechnen in `lib/chart.ts`). Jedes Diagramm
  bekommt einen Satz, was es zeigt (`description`), und lässt sich mit den Pfeiltasten Punkt für Punkt durchgehen.
  `DpsChart` und `DayChart` bereiten nur ihre Daten auf.
- Reiter: nur über `lib/components/Tabs.svelte`. Mit `href` sind es Unterseiten (Links, eigene Adresse je Reiter),
  ohne `href` Ansichten einer Seite (Reiterleiste mit Pfeiltasten); `underline` ist die schmale Form für Karten.
- Schriften (Design-Regeln vom 11.11.2026): Unbounded für Überschriften, IBM Plex für Text, lokal über
  Fontsource (`app.css`, `--font-heading`, `--font-sans`, `--font-mono`); Inhaltsbreite `--page-width`.

## Bot

Der Bereich „Bot“ (`/hub/admin/bot/…`, nur Admins) steuert TheWashBot und ersetzt dessen altes
Web-Dashboard. Der Bot läuft als eigener Dienst; der Hub fragt seine Steuer-API
(`bot/bot/admin/control.py` und `routes()` der Module) im internen Docker-Netz, Code in `modules/bot/routes.py`:

- `/api/admin/bot/<pfad>` → `<BOT_CONTROL_URL>/control/<pfad>` mit `Authorization: Bearer
  <BOT_CONTROL_KEY>`. Prüfen, speichern und Discord-Rechte setzen macht der Bot; der Hub prüft nur
  die Admin-Rolle und die Herkunft (wie überall bei ändernden Anfragen). Der Name des Admins geht
  als `X-Hub-User` mit und landet im Discord-Audit-Log.
- Lehnt der Bot den Schlüssel ab, antwortet der Hub mit 502 statt 401, damit die Web-Oberfläche
  den Admin nicht für abgemeldet hält. Nicht erreichbar: 502, keine Antwort: 504, nicht
  eingestellt: 503.
- Die Formular-Bereiche (Allgemein, Automod, Verwarnungen, Tickets, Community, Levelsystem,
  AION 2) beschreibt der Bot selbst: `GET …/sections` liefert Felder mit Typ,
  Beschriftung, Hinweis und Wert, `PUT …/sections/<id>` speichert. Im Web zeichnet
  `BotSection.svelte` daraus das Formular. Ein neues Feld braucht also nur einen Eintrag in
  `SECTIONS` im Bot.
- `POST …/run` (vom Hub selbst, nicht durchgereicht): Ein NexBoard schickt nach dem Upload seinen
  Run-Bericht an `POST /api/runs/{id}/report` (geprüft mit `nexproto.runreport.RunReport`); der Hub leitet
  ihn mit `guild_id` (`HUB_GUILD_ID`) und Link zum Run an den Bot weiter, der ihn postet.
- `POST …/run-link` (vom Hub selbst, nicht durchgereicht): Nach einem neuen Upload mit Kill meldet
  `modules/logs/routes.py` Dungeon, Start und Link, der Bot hängt „Im NexHub ansehen“ an den Discord-Post. Nur
  noch für NexBoards, die ihren Run selbst an den Bot schicken.
- Eigene Seiten haben, was kein einfaches Formular ist: Verifizierung, Level-Belohnungen,
  Ankündigungen, eigene Befehle, Benachrichtigungen, Sichtbarkeit (Rolle × Kanal).
- Discord-IDs sind überall Strings, als Zahl verlöre JavaScript die letzten Stellen.

## Login und Rollen

Discord-OAuth2 mit PKCE. Der Hub fragt nur `identify` ab und, wenn eine Mitgliedsrolle eingestellt
ist, `guilds.members.read`. Den Discord-Token gibt er direkt nach dem Login zurück; er speichert
nur ID, Name und Avatar.

| Rolle | Wer |
|---|---|
| Admin | Discord-ID steht in `HUB_ADMIN_IDS` |
| Mitglied | hat auf `HUB_GUILD_ID` die Rolle `HUB_MEMBER_ROLE_ID` |

Alle anderen kommen nicht hinein; die Login-Seite zeigt ihnen ihre Discord-ID zum Weitergeben.
Die Rolle wird bei jedem Login neu bestimmt. Sitzungen liegen in der Datenbank (nur der SHA-256
des Cookies) und laufen nach `HUB_SESSION_DAYS` (30) ab. Admins können unter Konten alle
Sitzungen eines Kontos beenden und Mitglieder sperren.

Alles, was etwas ändert (POST usw.) und mit Sitzungscookie kommt, muss von der eigenen Adresse
stammen (`Origin`-Prüfung in `main.py`), damit fremde Seiten nichts im Namen eines Browsers
auslösen können.

In der Discord-Anwendung (Developer Portal → OAuth2) muss `<HUB_BASE_URL>/api/auth/callback` als
Redirect eingetragen sein, also `https://<domain oder IP>/api/auth/callback`. Ändert sich
`HUB_BASE_URL`, muss die neue Adresse dort dazu, sonst lehnt Discord den Login ab. Bot und Hub
sind zwei getrennte Discord-Anwendungen: Der Redirect gehört in die des Hubs (`DISCORD_CLIENT_ID`).

## Einstellungen

Alles über Umgebungsvariablen, auf dem Server in `/srv/nexhub/.env` (Vorlage
[`infra/server/srv/nexhub/env.beispiel`](../infra/server/srv/nexhub/env.beispiel)):
`DATABASE_URL`, `HUB_BASE_URL`, `HUB_SECRET_KEY`, `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET`,
`HUB_ADMIN_IDS`, `HUB_GUILD_ID`, `HUB_MEMBER_ROLE_ID`, `HUB_WEB_DIR`, `HUB_DATA_DIR` (Ablage der Runs),
`BOT_CONTROL_URL` und `BOT_CONTROL_KEY` (Bereich „Bot“, siehe oben), `HUB_OPERATOR_*` und
`HUB_HOSTER` (Impressum, Datenschutz), `HUB_AION2_ENABLED` und `HUB_AION2_PAUSE`
(Charakterprofile, siehe oben).

## Entwickeln

```
cd hub/api && uv sync
uv run pytest -q                                   # Tests (SQLite)
uv run python -m nexhub_api.web_types              # nach Änderungen an Routen/Modellen: Typen fürs Web
TEST_DATABASE_URL=postgresql+asyncpg://… uv run pytest -q   # dieselben Tests gegen Postgres

cd hub/web && npm ci                               # braucht Node ≥ 22.17
npm run check && npm run build
npm run dev                                        # leitet /api an localhost:8000 weiter
```

## Auf dem Server

```
ssh waschsalon waschsalon-lock holen claude-… "Hub aktualisieren"
ssh waschsalon nexhub-update claude-… <branch>
ssh waschsalon waschsalon-lock freigeben claude-…
```

Erreichbar unter `HUB_BASE_URL` (siehe [`infra/README.md`](../infra/README.md)), zusätzlich per
Tunnel: `ssh -L 8080:127.0.0.1:80 waschsalon`, dann http://localhost:8080.
