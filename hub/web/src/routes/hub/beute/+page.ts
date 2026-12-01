import { api, apiLoad } from '#lib/api.ts';
import type { ArmoryItem } from '#modules/armory/api.ts';
import { PAGE, type CharacterInventory, type Loot, type LootPlayer, type LootPlayerDrop } from '#modules/loot/api.ts';
import type { PageLoad } from './$types';

const VIEWS = ['raten', 'spieler', 'inventar'] as const;
type View = (typeof VIEWS)[number];

// Ansicht, Filter, Spieler und Charakter stehen in der Adresse (?ansicht=spieler&spieler=Name&alle=1,
// ?ansicht=inventar&charakter=Name).
export const load: PageLoad = async ({ fetch, url }) => {
	const wantedView = url.searchParams.get('ansicht') as View;
	const view: View = VIEWS.includes(wantedView) ? wantedView : 'raten';
	const all = url.searchParams.get('alle') === '1';
	const none = { loot: null as Loot | null, players: [] as LootPlayer[], player: '', drops: [] as LootPlayerDrop[] };
	const inv = { inventories: [] as CharacterInventory[], char: url.searchParams.get('charakter') ?? '' };
	if (view === 'inventar')
		return { view, all, ...none, ...inv, inventories: await apiLoad<CharacterInventory[]>('/api/inventory', fetch) };
	if (view === 'raten') return { view, all, ...none, ...inv, loot: await apiLoad<Loot>('/api/loot', fetch) };

	const players = await apiLoad<LootPlayer[]>('/api/loot/players', fetch);
	// eigener Charakter: aus der Armory des Kontos; fehlt sie, der erste Spieler
	const mine = await api<ArmoryItem[]>('/api/armory', undefined, fetch).then(
		(l) => l.filter((c) => c.mine).map((c) => c.name),
		() => [] as string[]
	);
	const wanted = url.searchParams.get('spieler');
	const player =
		players.find((p) => p.name === wanted)?.name ?? players.find((p) => mine.includes(p.name))?.name ?? players[0]?.name ?? '';
	const drops = player
		? await apiLoad<LootPlayerDrop[]>(`/api/loot/players/${encodeURIComponent(player)}?limit=${PAGE}`, fetch)
		: [];
	return { view, all, ...none, ...inv, players, player, drops };
};
