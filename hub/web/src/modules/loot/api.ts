// Antwort von GET /api/loot (hub/api/nexhub_api/modules/loot/routes.py).

export type { Item as LootItem, Boss as LootBoss, Dungeon as LootDungeon, Loot } from '#lib/api-types.ts';
export type { PlayerDrop as LootPlayerDrop, PlayerDrops as LootPlayer } from '#lib/api-types.ts';

/** API-Stufen von niedrig nach hoch; im Spiel heißen sie Common, Rare, Epic (Legend), Unique, Heroic (Epic). */
const RANK = ['Common', 'Rare', 'Legend', 'Unique', 'Epic'];

/** „Selten und besser“; Gegenstände ohne bekannte Stufe bleiben sichtbar. */
export const rareOrBetter = (grade: string | null): boolean => grade === null || RANK.indexOf(grade) >= 1;

/** Zeilen je Seite der Spieler-Liste */
export const PAGE = 50;
