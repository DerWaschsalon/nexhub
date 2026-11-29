<!-- Erlittener Schaden eines Kampfes je Spieler: Summe, Treffer, Schaden je Treffer und wie oft er geblockt,
     pariert oder ausgehalten hat (actors[].received des Meters). Spalten ohne Werte fallen weg. -->
<script lang="ts">
	import Num from '#lib/components/Num.svelte';
	import { formatNumber } from '#lib/format.ts';
	import { t } from '#lib/i18n.svelte.ts';
	import type { Blocked, FightPlayer } from '../api.ts';
	import { classColor } from '../classes.ts';
	import PlayerName from './PlayerName.svelte';

	let { players }: { players: FightPlayer[] } = $props();

	const BLOCKS: (keyof Blocked)[] = ['shield_block', 'perfect_block', 'parry', 'perfect_parry', 'iron_wall'];
	const rows = $derived([...players].filter((p) => p.taken > 0).sort((a, b) => b.taken - a.taken));
	const blocks = $derived(BLOCKS.filter((k) => rows.some((p) => (p.blocked?.[k] ?? 0) > 0)));
	const top = $derived(rows[0]?.taken || 1);
</script>

<section class="glass pad">
	<h2>{t('logs.taken.title')}</h2>
	{#if !rows.length}
		<p class="dim">{t('logs.taken.none')}</p>
	{:else}
		<div class="table-wrap">
			<table class="table">
				<thead>
					<tr>
						<th>{t('logs.taken.col.player')}</th>
						<th class="right">{t('logs.taken.col.amount')}</th>
						<th></th>
						<th class="right">{t('logs.taken.col.hits')}</th>
						<th class="right">{t('logs.taken.col.avg')}</th>
						{#each blocks as k (k)}<th class="right">{t(`logs.taken.col.${k}`)}</th>{/each}
					</tr>
				</thead>
				<tbody>
					{#each rows as p (p.actor)}
						<tr>
							<td><PlayerName name={p.name} cls={p.cls} size={22} /></td>
							<td class="right num"><Num value={p.taken} /></td>
							<td>
								<span class="bar" aria-hidden="true">
									<span style:width="{(100 * p.taken) / top}%" style:background={classColor(p.cls)}></span>
								</span>
							</td>
							<td class="right num">{formatNumber(p.taken_hits)}</td>
							<td class="right num"><Num value={p.taken_hits ? p.taken / p.taken_hits : 0} dash /></td>
							{#each blocks as k (k)}
								<td class="right num">{p.blocked?.[k] ? formatNumber(p.blocked[k]) : '–'}</td>
							{/each}
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	{/if}
</section>

<style>
	h2 {
		font-size: 17px;
		margin-bottom: 14px;
	}
	.bar {
		display: block;
		height: 6px;
		width: 120px;
		border-radius: 999px;
		background: var(--shade);
		overflow: hidden;
	}
	.bar > span {
		display: block;
		height: 100%;
		border-radius: inherit;
	}
</style>
