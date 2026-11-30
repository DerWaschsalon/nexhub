# Persönliche Drops auf der Loot-Seite (Design)

Stand 2026-11-28, Wunsch Navonex. Betrifft Mitschnitt (`nexboard/capture`), Daemon, NexLog-Format (`proto`) und Hub.

## Wozu

Die Loot-Seite zeigt heute nur die Würfel-Beute der Gruppe (`lootRoll`), und das nur als Gegenstandsnummer. In AION 2
bekommt aber jedes Gruppenmitglied eigene Drops, und genau die interessieren: Was habe ich bekommen, was haben die
anderen bekommen, und wie oft fällt ein Gegenstand bei einem Boss.

## Ziele

1. **Spieler-Ansicht:** Für jeden Spieler (Auswahl, voreingestellt man selbst) die persönlichen Drops aus Dungeon-Runs:
   Gegenstand, Anzahl, Boss, Dungeon, Datum.
2. **Dropraten:** Je Dungeon und Boss die Rate jedes Gegenstands aus den persönlichen Drops aller, „1 von N Kills“
   mit Band, wie heute bei der Würfel-Beute (`loot/table.py`, `MIN_KILLS`). Die Würfel-Beute bleibt als eigene Spalte.
3. **Gegenstände lesbar:** Name, Symbol und Seltenheit statt „Item 110430050“.
4. **Seltenheit filtern:** Gezählt wird alles, angezeigt standardmäßig „Selten und besser“, per Schalter alles.

## Nicht-Ziele

- Drops außerhalb von Dungeon-Runs (offene Welt, Sammeln, Belohnungskarten): es gibt keinen Run, dem sie gehören.
- Drops fremder Spieler außerhalb der eigenen Gruppe (`Owner::Other`).
- Live-Anzeige im Overlay.

## Anti-Ziele

- Doppelt gezählte Kills: Spielen zwei NexBoard-Nutzer in derselben Gruppe, laden beide denselben Run hoch. Ihre Drops
  und Kills dürfen in den Raten nicht doppelt zählen.
- Trash-Drops beim Boss: Drops gehören zu dem Monster, von dem sie gefallen sind, nicht zum letzten Boss davor.
- Ein Hub-Update, das ältere NexBoards bricht.

## Ansätze

- **A. Drops mit genauer Herkunft (gewählt).** Der Mitschnitt gibt Drops samt Quell-Monster und Besitzer weiter, der
  Hub ordnet jeden Drop über das Quell-Monster genau einem Bosskampf zu.
- **B. Zuordnung nach Zeit.** Wie heute bei der Würfel-Beute: was kurz nach einem Boss-Kill fällt, zählt zu ihm.
  Verworfen, weil persönliche Drops ständig von Trash im Zeitfenster kommen und die Raten verfälschen.
- C. Live-Upload jedes Drops. Verworfen: neue Server-Schnittstellen, passt nicht zum Ablauf über Runs.

Navonex hat A gewählt.

## Datenlage (geprüft)

- A2Tools liest Drops (`capture/loot.rs`, Paket `1E 56`): Objekt, Quell-Entity, Gegenstand, Anzahl, Besitzer-Art und
  Besitzer-ID (Charakter-ID). `DataStorage::note_drops` macht daraus `DropSeen { source, mob, item, count, owner }`;
  `mob` ist der NPC-Code der Quelle, `owner` nur `You`/`Party`/`Other`. Abrufbar über `DataStorage::loot_since`.
- Die Gruppenliste in A2Tools (`party_members`, Schlüssel Name, Feld `dbid`) kennt Name und Charakter-ID jedes Mitglieds,
  ist aber privat. **Der Name des Besitzers fehlt also in `DropSeen`.**
- Unser `deckbar-capture` (`capture/src/feed.rs`) reicht heute `lootRoll` weiter, nicht `loot_since`.
- NexLog hat `loot: list[Loot] | None` (Würfel-Beute, ohne Namen). Neue Felder: erst Hub, dann NexBoards
  (Regel in `nexlog.py`).
- Gegenstandsdaten gibt es offiziell: `api-goats.plaync.com/aion2/v2.0/dict/search/item` liefert je Gegenstand `id`,
  `name`, `image` (Symbol auf `assets.playnccdn.com`, das der Hub schon nutzt), `grade`, `categoryName`;
  `.../game/item/grade` die Stufen (Common, Rare, Legend, Unique, Epic; Anzeigenamen Common bis Heroic). Sprachen über
  `locale` (de-DE, en-US).

**Nachtrag 30.11.2026:** In Dungeons trägt `1E 56` keine Boss-Beute. Replays von rund 180 Dungeon-Mitschnitten
(02. bis 30.11.) zeigten dort fast nur Besitzer-Art 1 aus Quellen, die keine Monster sind, und kein einziges
Würfel-Paket. Die Boss-Beute kommt als Inventar-Zugang (`LootEvent::Items`) 20 bis 40 s nach dem Kill. Seitdem
liest der Mitschnitt die eigene Beute aus dem Inventar und schreibt sie dem letzten Kill der Gruppe zu (eine
Zuordnung nach Zeit, gegen Trash abgesichert über den Monster-Abgleich im Hub); aus `1E 56` kommen nur noch die
Drops der Gruppe. `dropFeed` sagt das mit `own` an, ohne `own` gelten Drops als nicht mitgeschrieben.

## Aufbau

### 1. A2Tools: Besitzername im Drop

`DropSeen` bekommt `owner_name: Option<String>` (Name aus `party_members`/eigener Name, `None` bei `Other`).
Bevorzugt als PR an A2Tools (taengu/A2Tools-DPS-Meter), damit es bei Updates bleibt. Bis zum Merge als Patch unter
`nexboard/capture/patches/` (Mechanismus in `build.sh`/`update.sh` vorhanden). **Risiko:** Ein Patch kann bei einem
A2Tools-Update brechen (so war es bei 2.1.4); deshalb der Upstream-PR zuerst.

### 2. deckbar-capture: Feed `loot`

`feed.rs` liest `storage.loot_since(seq)` und schickt je Ereignis `PluginFeed { event: "loot", … }`. Nur zwei Arten:
`drops` (nur `You`/`Party`, mit `mob`, `item`, `count`, `owner_name`, `at`, `dungeon` aus `at_place`) und `kill`
(`entity`, `mob`, `by_you`, `by_party`, `at`). Gegenstände (`items`), Sammeln und Karten nicht.

### 3. Daemon: Drops im NexLog

`FeedBuffer("loot", …)` wie bei `lootRoll`; `hub.publish` legt die Drops des Run-Zeitraums als neues NexLog-Feld
`drops` bei. Ältere NexBoards schicken das Feld nicht: `None` = „nicht mitgeschrieben“, `[]` = „nichts gedroppt“.

### 4. Format (`proto/nexproto/nexlog.py`)

```
drops: list[Drop] | None = Field(None, max_length=2000)
Drop: t_ms int, mob int, item_id int, count int ≥ 1, owner str (Name, ≤ 64)
```

Kein neues `version`: wie `deaths` und `loot` ein optionales Feld. Reihenfolge beim Ausrollen: Hub zuerst.

### 5. Hub

- **Zuordnung:** `analysis.summarize` hängt an jeden getöteten Boss `drops: [{item_id, count, owner}]`, ausgewählt über
  `mob` des Drops gleich `mob` des Bosses und Zeit im Kampf bis kurz danach. `drops_tracked` wie `loot_tracked`.
- **Doppelte Uploads:** Ein Kill gilt als derselbe, wenn Boss (`mob`), Dungeon, Ende des Kampfs (± 30 s) und
  mindestens ein gemeinsamer Spieler übereinstimmen. Für Raten und Spieler-Ansicht zählt je Kill nur ein Upload
  (der mit den meisten Drops); Drops werden je (Kill, Besitzer, Gegenstand) nur einmal gezählt.
- **Gegenstände:** neue Tabelle `items` (id, Name de/en, Symbol, Seltenheit, Kategorie), gefüllt aus der offiziellen
  Schnittstelle: beim Start und dann täglich nur für Gegenstände, die in Drops oder Würfel-Beute vorkommen und fehlen.
  Ohne Netz bleibt die Seite bei der Nummer.
- **API:** `GET /api/loot` erweitert um die persönlichen Raten je Boss (`drops`, `kills`, `one_in`, Band) neben der
  Würfel-Beute; neu `GET /api/loot/players/{name}` (Drops eines Spielers, neueste zuerst, seitenweise) und
  `GET /api/loot/players` (Spieler mit Drops). Gegenstände kommen mit Name, Symbol, Seltenheit aus der Antwort.
- **Seite `/hub/beute`:** zwei Reiter „Dropraten“ und „Spieler“. Dropraten: Dungeon-Reiter wie heute, je Boss eine
  Tabelle mit Symbol, Name in Seltenheitsfarbe, persönlicher Rate und Würfel-Rate. Spieler: Auswahl (voreingestellt der
  eigene Charakter aus der Armory), Liste der Drops. Schalter „Nur Selten und besser“ (an) auf beiden Reitern.

## Abstimmung

- Fabio informieren (Issue #69), bevor gebaut wird: neues NexLog-Feld und Änderung am Mitschnitt.
- Upstream-PR an A2Tools für `owner_name`.

## Was der Builder entscheidet

- Genaues Zeitfenster der Zuordnung nach dem Kampfende und Feinheiten der Kill-Gleichheit, solange die Anti-Ziele halten.
- Aufteilung der Schnittstellen-Abfragen an die offizielle Gegenstandsdatenbank (je ID oder seitenweise), mit
  Zeitlimit und ohne Abfrage im Anfragepfad.
- Farben der Seltenheit (an die Spielfarben angelehnt).
- Tests: Mitschnitt mit einer aufgezeichneten Drop-Folge, Daemon mit nachgebautem Feed, Hub mit Zuordnung,
  Doppel-Upload und Seltenheitsfilter.
