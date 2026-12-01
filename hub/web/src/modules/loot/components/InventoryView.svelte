<!-- Beute, Reiter „Inventar“: Tasche und persönliches Lager der eigenen Charaktere, wie das NexBoard sie
     zuletzt gemeldet hat (GET /api/inventory, hub/api/nexhub_api/modules/loot/inventory.py). Kennzahlen,
     Hinweis auf bald ablaufende Gegenstände, Filter nach Ort, Name und Seltenheit, Liste nach Kategorie.
     Der Marktwert folgt, sobald es eine Preisquelle gibt; gebundene Gegenstände („(Bound)“) sind nicht
     handelbar. -->
<script lang="ts">
	import { formatMs, formatNumber } from '#lib/format.ts';
	import { t } from '#lib/i18n.svelte.ts';
	import { gradeColor } from '#modules/logs/grades.ts';
	import { GRADE_ORDER, bound, expiringSoon, type CharacterInventory, type InventoryItem } from '../api.ts';
	import ItemCell from './ItemCell.svelte';

	let {
		chars,
		char,
		onchar
	}: { chars: CharacterInventory[]; char: string; onchar: (name: string) => void } = $props();

	const inv = $derived(chars.find((c) => c.name === char) ?? chars[0]);
	const now = Date.now();

	let place = $state<'alle' | 'bag' | 'warehouse'>('alle');
	let query = $state('');
	let grades = $state<string[]>([]);

	const items = $derived(inv?.items ?? []);
	const count = (p: string) => items.filter((i) => i.place === p).length;
	const soon = $derived(items.filter((i) => expiringSoon(i, now)).sort((a, b) => a.expires_ms! - b.expires_ms!));
	const present = $derived(GRADE_ORDER.filter((g) => items.some((i) => i.grade === g)));

	const shown = $derived(
		items.filter(
			(i) =>
				(place === 'alle' || i.place === place) &&
				(!grades.length || grades.includes(i.grade ?? '')) &&
				(!query.trim() || (i.name ?? String(i.item_id)).toLowerCase().includes(query.trim().toLowerCase()))
		)
	);
	const groups = $derived.by(() => {
		const by = new Map<string, InventoryItem[]>();
		for (const i of shown) {
			const k = i.category ?? '';
			by.set(k, [...(by.get(k) ?? []), i]);
		}
		return [...by].sort(([a], [b]) => (a === '' ? 1 : b === '' ? -1 : a.localeCompare(b)));
	});

	const toggle = (g: string) => (grades = grades.includes(g) ? grades.filter((x) => x !== g) : [...grades, g]);

	/** „vor 5 Min.“, „vor 3 Std.“, „vor 2 Tagen“ */
	function ago(iso: string): string {
		const min = Math.max(0, Math.round((now - new Date(iso).getTime()) / 60000));
		if (min < 1) return t('inv.agoNow');
		if (min < 60) return t('inv.agoMin', { n: min });
		if (min < 48 * 60) return t('inv.agoHours', { n: Math.round(min / 60) });
		return t('inv.agoDays', { n: Math.round(min / 1440) });
	}
	/** Restzeit bis zum Ablauf: „2 Tage“, „5 Std.“ */
	function left(ms: number): string {
		const h = Math.max(0, Math.round((ms - now) / 3600000));
		return h < 48 ? t('inv.leftHours', { n: h }) : t('inv.leftDays', { n: Math.round(h / 24) });
	}
</script>

{#if !inv}
	<p class="notice">{t('inv.none')}</p>
{:else}
	<div class="chars" role="group" aria-label={t('inv.char')}>
		{#each chars as c (c.name)}
			<button class="who" class:on={c.name === inv.name} aria-pressed={c.name === inv.name} onclick={() => onchar(c.name)}>
				<b>{c.name}</b>
				<small>{t('inv.updated', { ago: ago(c.updated_at) })}</small>
			</button>
		{/each}
	</div>

	<section class="kpis" aria-label={t('inv.title')}>
		<div class="glass kpi"><span class="dim">{t('inv.bag')}</span><b>{formatNumber(count('bag'))}</b><small>{t('inv.kinds')}</small></div>
		<div class="glass kpi"><span class="dim">{t('inv.warehouse')}</span><b>{formatNumber(count('warehouse'))}</b><small>{t('inv.kinds')}</small></div>
		<div class="glass kpi">
			<span class="dim">{t('inv.expiring')}</span><b class:warn={soon.length > 0}>{formatNumber(soon.length)}</b><small>{t('inv.within7')}</small>
		</div>
		<div class="glass kpi"><span class="dim">{t('inv.value')}</span><b class="faint">–</b><small>{t('inv.later')}</small></div>
	</section>

	{#if soon.length}
		<div class="notice soon">
			<b>{t('inv.soonTitle')}</b>
			{soon
				.slice(0, 4)
				.map((i) => `${i.name ?? t('loot.item', { id: i.item_id })} (${left(i.expires_ms!)})`)
				.join(' · ')}{soon.length > 4 ? ` · +${soon.length - 4}` : ''}
		</div>
	{/if}

	<div class="filters">
		<div class="seg" role="group" aria-label={t('inv.place')}>
			{#each [['alle', t('inv.all')], ['bag', t('inv.bag')], ['warehouse', t('inv.warehouse')]] as [id, label] (id)}
				<button class:on={place === id} aria-pressed={place === id} onclick={() => (place = id as typeof place)}>{label}</button>
			{/each}
		</div>
		<input class="input search" type="search" placeholder={t('inv.search')} aria-label={t('inv.search')} bind:value={query} />
		<div class="grades" role="group" aria-label={t('inv.grade')}>
			{#each present as g (g)}
				<button class="chip grade" class:on={grades.includes(g)} style:--grade={gradeColor(g)} aria-pressed={grades.includes(g)} onclick={() => toggle(g)}>
					{t(`inv.grade.${g}`)}
				</button>
			{/each}
		</div>
	</div>

	{#if !shown.length}
		<p class="dim">{t('loot.noRows')}</p>
	{:else}
		{#each groups as [cat, list] (cat)}
			<h3 class="cat">{cat || t('inv.otherCat')} <span class="faint">{list.length}</span></h3>
			<div class="table-wrap">
				<table class="table">
					<thead>
						<tr>
							<th>{t('loot.col.item')}</th>
							<th class="right">{t('loot.col.count')}</th>
							<th>{t('inv.place')}</th>
							<th>{t('inv.expires')}</th>
							<th class="right">{t('inv.value')}</th>
						</tr>
					</thead>
					<tbody>
						{#each list as i (`${i.item_id}:${i.place}`)}
							<tr>
								<td><ItemCell id={i.item_id} name={i.name} icon={i.icon} grade={i.grade} /></td>
								<td class="right num">{formatNumber(i.count)}</td>
								<td class="dim">{i.place === 'bag' ? t('inv.bag') : t('inv.warehouse')}</td>
								<td class:warn={expiringSoon(i, now)} class:dim={!expiringSoon(i, now)}>
									{i.expires_ms ? formatMs(i.expires_ms) : '–'}
								</td>
								<td class="right faint">{bound(i) ? t('inv.bound') : '–'}</td>
							</tr>
						{/each}
					</tbody>
				</table>
			</div>
		{/each}
	{/if}
{/if}

<style>
	.chars {
		display: flex;
		flex-wrap: wrap;
		gap: 8px;
		margin-bottom: 14px;
	}
	.who {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: 2px;
		padding: 8px 14px;
		border-radius: var(--radius);
		border: 1px solid var(--edge-soft);
		background: var(--fill);
		color: var(--text);
		cursor: pointer;
	}
	.who.on {
		border-color: var(--accent);
		background: color-mix(in srgb, var(--accent) 12%, transparent);
	}
	.who small {
		font-size: 12px;
		color: var(--faint);
	}
	.kpis {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
		gap: 12px;
		margin-bottom: 14px;
	}
	.kpi {
		display: flex;
		flex-direction: column;
		gap: 4px;
		padding: 16px 18px;
		border-radius: 12px;
	}
	.kpi b {
		font-size: 26px;
		font-weight: 600;
	}
	.kpi small {
		font-size: 12px;
		color: var(--faint);
	}
	.warn {
		color: var(--warn);
	}
	.faint {
		color: var(--faint);
	}
	.soon {
		margin-bottom: 14px;
		font-size: 14px;
	}
	.soon b {
		margin-right: 6px;
	}
	.filters {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 10px 14px;
		margin-bottom: 14px;
	}
	.seg {
		display: inline-flex;
		border: 1px solid var(--edge-soft);
		border-radius: var(--radius);
		overflow: hidden;
	}
	.seg button {
		padding: 6px 14px;
		border: 0;
		background: transparent;
		color: var(--dim);
		cursor: pointer;
		font: inherit;
		font-size: 14px;
	}
	.seg button.on {
		background: color-mix(in srgb, var(--accent) 16%, transparent);
		color: var(--accent);
	}
	.search {
		width: 220px;
		max-width: 100%;
	}
	.grades {
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
	}
	.grade {
		cursor: pointer;
		color: color-mix(in srgb, var(--grade) 78%, var(--text));
	}
	.grade.on {
		border-color: var(--grade);
		background: color-mix(in srgb, var(--grade) 18%, transparent);
	}
	.cat {
		margin: 18px 0 8px;
		font-size: 14px;
		font-weight: 600;
	}
	.cat .faint {
		font-weight: 400;
		margin-left: 6px;
	}
</style>
