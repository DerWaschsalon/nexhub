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

/** Marktwert einer Zeile (Anzahl × günstigstes Angebot); null: gebunden oder ohne Preis */
export const value = (i: InventoryItem): number | null => (i.tradable && i.unit_price != null ? i.count * i.unit_price : null);

/** Läuft in den nächsten 7 Tagen ab */
export const expiringSoon = (i: InventoryItem, now: number): boolean =>
	i.expires_ms != null && i.expires_ms - now < 7 * 86400000;
