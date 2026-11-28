import { api, apiLoad } from '#lib/api.ts';
import type { ArmoryItem } from '#modules/armory/api.ts';
import { PAGE, type Loot, type LootPlayer, type LootPlayerDrop } from '#modules/loot/api.ts';
import type { PageLoad } from './$types';

// Ansicht, Filter und Spieler stehen in der Adresse (?ansicht=spieler&spieler=Name&alle=1).
export const load: PageLoad = async ({ fetch, url }) => {
	const view = url.searchParams.get('ansicht') === 'spieler' ? 'spieler' : 'raten';
	const all = url.searchParams.get('alle') === '1';
	if (view === 'raten') return { view, all, loot: await apiLoad<Loot>('/api/loot', fetch), players: [] as LootPlayer[], player: '', drops: [] as LootPlayerDrop[] };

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
	return { view, all, loot: null as Loot | null, players, player, drops };
};
