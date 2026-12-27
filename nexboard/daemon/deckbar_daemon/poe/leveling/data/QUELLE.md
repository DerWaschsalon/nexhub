# Herkunft der Daten

Alles stammt aus [Exile-UI](https://github.com/Lailloken/Exile-UI) (Lailloken, MIT, siehe
`LICENSE-Exile-UI.md`): `data/english/[leveltracker] *.json` und `img/GUI/leveling tracker/`.

| Ordner | Inhalt | Stand |
|---|---|---|
| `poe1/` | `areas.json`, `gems.json`, `default-guide.json`, `hints/` | Commit 535086b (18.11.2026) |
| `poe2/` | `areas 2.json`, `default guide 2.json`, `hints 2/` (hier ohne die 2 im Namen) | Commit 7070974 (27.12.2026) |
| `icons/` | Symbole für beide Spiele; bei denen von PoE 2 ist der schwarze Grund hier durchsichtig (das Original blendet ihn beim Zeichnen aus) | wie oben |

Beim Aktualisieren die Dateien eines Spiels und seine Layout-Bilder gemeinsam übernehmen und den Commit hier
eintragen. Neue Symbole kommen auch in `GUIDE_ICONS` (nexproto), sonst fehlen sie auf der Leiste.
