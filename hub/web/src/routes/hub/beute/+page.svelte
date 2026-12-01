<!-- Modul Beute: zwei Ansichten. „Dropraten“: Dungeon wählen, je Boss zuerst die persönlichen Drops, dann
     die Gruppen-Würfe, jeweils mit „bei wie vielen Siegen“ und, ab genug Siegen, der Rate „1 zu N“ mit dem
     Band, in dem die wahre Rate wahrscheinlich liegt. „Spieler“: was ein Spieler bekommen hat, neueste zuerst.
     „Inventar“: Tasche und Lager der eigenen Charaktere (modules/loot/components/InventoryView.svelte).
     Ansicht, Filter, Spieler und Charakter stehen in der Adresse. -->
<script lang="ts">
	import { goto } from '$app/navigation';
	import { page } from '$app/state';
	import Fold from '#lib/components/Fold.svelte';
	import Tabs from '#lib/components/Tabs.svelte';
	import { api } from '#lib/api.ts';
	import { formatMs, formatNumber } from '#lib/format.ts';
	import { t } from '#lib/i18n.svelte.ts';
	import { PAGE, rareOrBetter, type LootItem, type LootPlayerDrop } from '#modules/loot/api.ts';
	import InventoryView from '#modules/loot/components/InventoryView.svelte';
	import ItemCell from '#modules/loot/components/ItemCell.svelte';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	/** Adresse mit geänderten Suchparametern; null entfernt den Parameter */
	function go(changes: Record<string, string | null>) {
		const q = new URLSearchParams(page.url.search);
		for (const [k, v] of Object.entries(changes)) {
			if (v === null) q.delete(k);
			else q.set(k, v);
		}
		const s = q.toString();
		goto(s ? `?${s}` : page.url.pathname, { replaceState: true });
	}

	const views = $derived([
		{ id: 'raten', label: t('loot.view.rates') },
		{ id: 'spieler', label: t('loot.view.players') },
		{ id: 'inventar', label: t('inv.title') }
	]);
	const keep = (grade: string | null) => data.all || rareOrBetter(grade);
	const shown = (items: LootItem[]) => items.filter((i) => keep(i.grade));

	// Dropraten
	const dungeons = $derived(data.loot?.dungeons ?? []);
	let chosen = $state<string | null>(null);
	const dungeon = $derived(dungeons.find((d) => String(d.dungeon_id) === chosen) ?? dungeons[0]);
	const tabs = $derived(
		dungeons.map((d) => ({ id: String(d.dungeon_id), label: d.difficulty ? `${d.dungeon} · ${d.difficulty}` : d.dungeon }))
	);
	const band = (item: LootItem) =>
		t('loot.band', { low: formatNumber(item.one_in_low ?? 0), high: formatNumber(item.one_in_high ?? 0) });

	// Spieler: erste Seite vom Server, weitere hängen an; wechselt Spieler oder Seite, beginnt es neu
	let extra = $state<LootPlayerDrop[]>([]);
	let more = $state(true);
	let busy = $state(false);
	let error = $state('');
	$effect(() => {
		void data.drops;
		extra = [];
		more = data.drops.length >= PAGE;
		error = '';
	});
	const rows = $derived([...data.drops, ...extra].filter((d) => keep(d.grade)));

	async function loadMore() {
		const all = [...data.drops, ...extra];
		if (!all.length) return;
		busy = true;
		error = '';
		try {
			const next = await api<LootPlayerDrop[]>(
				`/api/loot/players/${encodeURIComponent(data.player)}?limit=${PAGE}&before_ms=${all[all.length - 1].t_ms}`
			);
			extra = [...extra, ...next];
			more = next.length > 0;
		} catch (e) {
			error = e instanceof Error ? e.message : String(e);
		} finally {
			busy = false;
		}
	}
</script>

{#snippet rates(items: LootItem[], empty: string)}
	{#if !items.length}
		<p class="dim">{empty}</p>
	{:else}
		<div class="table-wrap">
			<table class="table">
				<thead>
					<tr>
						<th>{t('loot.col.item')}</th>
						<th class="right">{t('loot.col.drops')}</th>
						<th class="right">{t('loot.col.rate')}</th>
						<th class="right">{t('loot.col.band')}</th>
					</tr>
				</thead>
				<tbody>
					{#each items as item (item.item_id)}
						<tr>
							<td><ItemCell id={item.item_id} name={item.name} icon={item.icon} grade={item.grade} /></td>
							<td class="right num">{item.drops} / {item.kills}</td>
							{#if item.one_in === null}
								<td class="right dim" colspan="2">{t('loot.tooFew', { n: data.loot?.min_kills ?? 0 })}</td>
							{:else}
								<td class="right num">{t('loot.oneIn', { n: formatNumber(item.one_in) })}</td>
								<td class="right num dim">{band(item)}</td>
							{/if}
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	{/if}
{/snippet}

<svelte:head><title>{t('loot.title')} · NexHub</title></svelte:head>

<header class="page-head">
	<h1>{t('loot.title')}</h1>
	<p class="dim">{t('loot.intro')}</p>
</header>

<div class="bar">
	<Tabs tabs={views} active={data.view} onselect={(id) => go({ ansicht: id === 'raten' ? null : id })} label={t('loot.title')} />
	{#if data.view !== 'inventar'}
		<label class="check">
			<input type="checkbox" checked={!data.all} onchange={(e) => go({ alle: e.currentTarget.checked ? null : '1' })} />
			{t('loot.rareOnly')}
		</label>
	{/if}
</div>

{#if data.view === 'inventar'}
	<p class="dim intro">{t('inv.intro')}</p>
	<InventoryView chars={data.inventories} char={data.char} onchar={(name) => go({ charakter: name })} />
{:else if data.view === 'raten'}
	{#if !dungeon}
		<p class="notice">{t('loot.none')}</p>
	{:else}
		<div class="pick">
			<Tabs {tabs} active={String(dungeon.dungeon_id)} onselect={(id) => (chosen = id)} label={t('loot.view.rates')} />
			<span class="chip accent">{t('loot.runs', { n: dungeon.runs })}</span>
		</div>

		{#each dungeon.bosses as boss (boss.mob)}
			{@const personal = shown(boss.personal)}
			<div class="boss">
				<Fold
					id="loot.{boss.mob}"
					title={boss.name}
					hint={[boss.player_kills ? t('loot.playerKills', { n: boss.player_kills }) : '', t('loot.kills', { n: boss.kills })]
						.filter(Boolean)
						.join(' · ')}
					open
				>
					{#if boss.personal.length}
						{@render rates(personal, t('loot.noRows'))}
						{#if boss.items.length}<h3 class="sub">{t('loot.rolls')}</h3>{/if}
					{/if}
					{#if boss.items.length || !boss.personal.length}
						<div class:small={boss.personal.length > 0}>
							{@render rates(shown(boss.items), boss.items.length ? t('loot.noRows') : t('loot.noDrops'))}
						</div>
					{/if}
				</Fold>
			</div>
		{/each}
	{/if}
{:else if !data.players.length}
	<p class="notice">{t('loot.noPlayers')}</p>
{:else}
	<div class="field who">
		<label for="player">{t('loot.player')}</label>
		<select id="player" class="input" value={data.player} onchange={(e) => go({ spieler: e.currentTarget.value })}>
			{#each data.players as p (p.name)}
				<option value={p.name}>{p.name} ({formatNumber(p.drops)})</option>
			{/each}
		</select>
	</div>

	{#if !rows.length}
		<p class="dim">{t('loot.noRows')}</p>
	{:else}
		<div class="table-wrap">
			<table class="table">
				<thead>
					<tr>
						<th>{t('loot.col.when')}</th>
						<th>{t('loot.col.dungeon')}</th>
						<th>{t('loot.col.boss')}</th>
						<th>{t('loot.col.item')}</th>
						<th class="right">{t('loot.col.count')}</th>
					</tr>
				</thead>
				<tbody>
					{#each rows as d (`${d.t_ms}:${d.item_id}:${d.boss}`)}
						<tr>
							<td class="num dim">{formatMs(d.t_ms)}</td>
							<td>{d.dungeon}</td>
							<td>{d.boss}</td>
							<td><ItemCell id={d.item_id} name={d.name} icon={d.icon} grade={d.grade} /></td>
							<td class="right num">{d.count}</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	{/if}
	{#if error}<p class="notice">{error}</p>{/if}
	{#if more}
		<p class="more"><button class="btn" onclick={loadMore} disabled={busy}>{t('loot.more')}</button></p>
	{/if}
{/if}

<style>
	.bar,
	.pick {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: 10px 16px;
		margin-bottom: 14px;
	}
	.check {
		display: inline-flex;
		align-items: center;
		gap: 8px;
		font-size: 14px;
		color: var(--dim);
		cursor: pointer;
	}
	.boss {
		margin-bottom: 14px;
	}
	.sub {
		margin: 18px 0 8px;
		font-size: 13px;
		font-weight: 600;
		color: var(--dim);
	}
	.small {
		font-size: 13px;
	}
	.who {
		max-width: 320px;
		margin-bottom: 14px;
	}
	.more {
		margin-top: 14px;
	}
	.intro {
		margin: 0 0 14px;
		font-size: 14px;
	}
</style>
