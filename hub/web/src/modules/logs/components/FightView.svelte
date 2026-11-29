<!-- Ein Bosskampf: Reiter Schaden (Verlauf, Rangliste, Gruppe mit Stagger und Ping), Heilung, Erlitten,
     Fähigkeiten, Zeitleiste, Tode (mit Ursache und Warnung, wenn das Radar im NexBoard lief). -->
<script lang="ts">
	import Tabs from '#lib/components/Tabs.svelte';
	import type { Snippet } from 'svelte';
	import { formatDuration } from '#lib/format.ts';
	import { t } from '#lib/i18n.svelte.ts';
	import { playerId, type Fight, type Player } from '../api.ts';
	import { skillName } from '../names.svelte.ts';
	import BuffTimeline from './BuffTimeline.svelte';
	import DpsChart from './DpsChart.svelte';
	import GroupTable from './GroupTable.svelte';
	import HealView from './HealView.svelte';
	import PlayerName from './PlayerName.svelte';
	import RankBars from './RankBars.svelte';
	import SkillTable from './SkillTable.svelte';
	import SkillTimeline from './SkillTimeline.svelte';
	import TakenTable from './TakenTable.svelte';

	/** badge: Zusatz je Spieler in der Rangliste, von der Seite mitgegeben (z. B. der Parse) */
	let { fight, badge }: { fight: Fight; badge?: Snippet<[Player]> } = $props();

	type Tab = 'damage' | 'heal' | 'taken' | 'skills' | 'timeline' | 'deaths';
	const TABS: Tab[] = ['damage', 'heal', 'taken', 'skills', 'timeline', 'deaths'];

	let tab = $state<Tab>('damage');
	let player = $state<string | null>(null);
	const selected = $derived(fight.players.find((p) => playerId(p) === player) ?? fight.players[0]);
</script>

{#snippet picker()}
	<div class="tabs pick" role="radiogroup" aria-label={t('logs.player.pick')}>
		{#each fight.players as p (p.actor)}
			<button type="button" role="radio" aria-checked={p.actor === selected.actor} class:active={p.actor === selected.actor}
				onclick={() => (player = playerId(p))}>
				<PlayerName name={p.name} cls={p.cls} />
			</button>
		{/each}
	</div>
{/snippet}

<Tabs tabs={TABS.map((id) => ({ id, label: t(`logs.tab.${id}`, { n: fight.deaths.length }) }))} active={tab}
	onselect={(id) => (tab = id as Tab)}>
	<span class="chip result" class:ok={fight.killed} class:danger={!fight.killed}>
		{t(fight.killed ? 'logs.fight.killed' : 'logs.fight.wipe')}
	</span>
</Tabs>

{#if tab === 'damage'}
	<section class="glass pad">
		<h2>{t('logs.chart.title')}</h2>
		<DpsChart {fight} highlight={player} />
	</section>
	<section class="glass pad">
		<h2>{t('logs.rank.title')}</h2>
		<p class="dim hint">{t('logs.rank.hint')}</p>
		<RankBars players={fight.players} selected={player} onSelect={(n) => (player = player === n ? null : n)} {badge} />
	</section>
	<GroupTable {fight} />
{:else if tab === 'heal'}
	<HealView heal={fight.heal} />
{:else if tab === 'taken'}
	<TakenTable players={fight.players} />
{:else if tab === 'skills' && selected}
	<section class="glass pad">
		{@render picker()}
		{#key selected.actor}<SkillTable player={selected} boss={fight.name} />{/key}
	</section>
{:else if tab === 'timeline' && selected}
	<section class="glass pad">
		{@render picker()}
		{#key selected.actor}<SkillTimeline player={selected} durationMs={fight.duration_ms} boss={fight.name} />{/key}
	</section>
	<section class="glass pad">
		<h2>{t('logs.timeline.buffs')}</h2>
		<BuffTimeline buffs={fight.buffs} actor={selected.actor} target={fight.target} playerName={selected.name}
			boss={fight.name} durationMs={fight.duration_ms} />
	</section>
{:else if tab === 'deaths'}
	<section class="glass pad">
		{#if fight.deaths.length === 0}
			<p class="dim">{t('logs.deaths.none')}</p>
		{:else}
			<div class="table-wrap">
				<table class="table">
					<thead>
						<tr>
							<th>{t('logs.deaths.time')}</th>
							<th>{t('logs.deaths.player')}</th>
							<th>{t('logs.deaths.cause')}</th>
							<th>{t('logs.deaths.revived')}</th>
						</tr>
					</thead>
					<tbody>
						{#each fight.deaths as d, i (i)}
							<tr>
								<td class="num">{formatDuration(d.t_ms)}</td>
								<td><PlayerName name={d.name} cls={fight.players.find((x) => x.name === d.name)?.cls ?? null} /></td>
								<td>
									{#if d.skill != null}
										{skillName(d.skill)}
										<span class="dim small">
											{d.warning
												? t('logs.deaths.warned', { w: d.warning, s: ((d.lead_ms ?? 0) / 1000).toFixed(1) })
												: t('logs.deaths.unwarned')}
										</span>
									{:else}<span class="dim">–</span>{/if}
								</td>
								<td class="dim num">
									{d.revived_ms != null ? t('logs.deaths.after', { d: formatDuration(d.revived_ms - d.t_ms) }) : t('logs.deaths.no')}
								</td>
							</tr>
						{/each}
					</tbody>
				</table>
			</div>
		{/if}
	</section>
{/if}

<style>
	.small {
		font-size: 12px;
		display: block;
	}
	h2 {
		font-size: 17px;
		margin-bottom: 14px;
	}
	.hint {
		margin: -8px 0 12px;
		font-size: 13px;
	}
	.result {
		margin-left: auto;
	}
	.pick {
		flex-wrap: wrap;
		margin-bottom: 14px;
	}
</style>
