<!-- Die Gruppe in einem Kampf: Stufe, Gear Score und Kampfkraft laut Meter, dazu DPS, HPS, erlittener Schaden
     und Stagger; darunter die Stagger-Leisten des Bosses und der Ping der Aufnahme. -->
<script lang="ts">
	import Num from '#lib/components/Num.svelte';
	import { formatDuration, formatNumber } from '#lib/format.ts';
	import { t } from '#lib/i18n.svelte.ts';
	import type { Fight } from '../api.ts';
	import PlayerName from './PlayerName.svelte';

	let { fight }: { fight: Fight } = $props();

	const hps = $derived(new Map(fight.heal.map((h) => [h.actor, h.hps])));
	const anyStagger = $derived(fight.players.some((p) => p.stagger > 0));
	const RESULTS = ['break', 'reset', 'death', 'despawn', 'fightEnd'];
	const result = (r: string, missing: number) =>
		RESULTS.includes(r) ? t(`logs.stagger.result.${r}`, { m: formatNumber(missing) }) : r || '–';
	// negative Zeiten: die Leiste lief schon vor dem Kampf
	const at = (ms: number) => (ms < 0 ? `−${formatDuration(-ms)}` : formatDuration(ms));
</script>

<section class="glass pad">
	<header class="head">
		<h2>{t('logs.group.title')}</h2>
		{#if fight.ping}<span class="dim">{t('logs.ping', { avg: fight.ping.avg, max: fight.ping.max })}</span>{/if}
	</header>
	<div class="table-wrap">
		<table class="table">
			<thead>
				<tr>
					<th>{t('logs.group.col.player')}</th>
					<th class="right">{t('logs.group.col.level')}</th>
					<th class="right">{t('logs.group.col.gs')}</th>
					<th class="right">{t('logs.group.col.cp')}</th>
					<th class="right">{t('logs.group.col.dps')}</th>
					<th class="right">{t('logs.group.col.hps')}</th>
					<th class="right">{t('logs.group.col.taken')}</th>
					{#if anyStagger}<th class="right">{t('logs.group.col.stagger')}</th>{/if}
				</tr>
			</thead>
			<tbody>
				{#each fight.players as p (p.actor)}
					<tr>
						<td><PlayerName name={p.name} cls={p.cls} size={22} /></td>
						<td class="right num">{p.level ?? '–'}</td>
						<td class="right num">{p.gear_score != null ? formatNumber(p.gear_score) : '–'}</td>
						<td class="right num">{p.combat_power != null ? formatNumber(p.combat_power) : '–'}</td>
						<td class="right num">{formatNumber(p.dps)}</td>
						<td class="right num">{hps.get(p.actor) ? formatNumber(hps.get(p.actor)!) : '–'}</td>
						<td class="right num"><Num value={p.taken} dash /></td>
						{#if anyStagger}<td class="right num">{p.stagger ? formatNumber(p.stagger) : '–'}</td>{/if}
					</tr>
				{/each}
			</tbody>
		</table>
	</div>
</section>

{#if fight.stagger.length}
	<section class="glass pad">
		<h2>{t('logs.stagger.title')}</h2>
		<div class="table-wrap">
			<table class="table">
				<thead>
					<tr>
						<th>{t('logs.stagger.col.from')}</th>
						<th>{t('logs.stagger.col.to')}</th>
						<th class="right">{t('logs.stagger.col.max')}</th>
						<th>{t('logs.stagger.col.result')}</th>
					</tr>
				</thead>
				<tbody>
					{#each fight.stagger as s, i (i)}
						<tr>
							<td class="num">{at(s.start_ms)}</td>
							<td class="num">{at(s.end_ms)}</td>
							<td class="right num">{formatNumber(s.max)}</td>
							<td class:ok={s.result === 'break'}>{result(s.result, s.missing)}</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	</section>
{/if}

<style>
	.head {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: 4px 14px;
		margin-bottom: 14px;
	}
	h2 {
		font-size: 17px;
	}
	section > h2 {
		margin-bottom: 14px;
	}
	.head span {
		font-size: 14px;
	}
	.ok {
		color: var(--ok);
	}
</style>
