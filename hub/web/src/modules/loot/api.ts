// Antwort von GET /api/loot (hub/api/nexhub_api/modules/loot/routes.py).
import type { InventoryItem } from '#lib/api-types.ts';

export type { Item as LootItem, Boss as LootBoss, Dungeon as LootDungeon, Loot } from '#lib/api-types.ts';
export type { PlayerDrop as LootPlayerDrop, PlayerDrops as LootPlayer } from '#lib/api-types.ts';

/** API-Stufen von niedrig nach hoch; im Spiel heißen sie Common, Rare, Epic (Legend), Unique, Heroic (Epic). */
const RANK = ['Common', 'Rare', 'Legend', 'Unique', 'Epic'];

/** „Selten und besser“; Gegenstände ohne bekannte Stufe bleiben sichtbar. */
export const rareOrBetter = (grade: string | null): boolean => grade === null || RANK.indexOf(grade) >= 1;

/** Zeilen je Seite der Spieler-Liste */
export const PAGE = 50;

// Antwort von GET /api/inventory (hub/api/nexhub_api/modules/loot/inventory.py)
export type { CharacterInventory, InventoryItem } from '#lib/api-types.ts';

/** Stufen für die Filter-Chips, von niedrig nach hoch */
export const GRADE_ORDER = RANK;

/** Gebunden: die Gegenstandsdaten hängen „(Bound)“ an den Namen; nicht handelbar, also ohne Marktwert */
export const bound = (i: InventoryItem): boolean => /\(Bound\)\s*$/.test(i.name ?? '');

/** Läuft in den nächsten 7 Tagen ab */
export const expiringSoon = (i: InventoryItem, now: number): boolean =>
	i.expires_ms != null && i.expires_ms - now < 7 * 86400000;
