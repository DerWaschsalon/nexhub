<!-- Heilung eines Kampfes: je Spieler Summe, HPS, Gruppenheilung und Regeneration; ein Klick zeigt darunter
     seine Heilfähigkeiten (aus details.healSkills des Meters, Schilde zählen mit). -->
<script lang="ts">
	import Num from '#lib/components/Num.svelte';
	import { formatNumber, formatPct } from '#lib/format.ts';
	import { t } from '#lib/i18n.svelte.ts';
	import type { HealPlayer } from '../api.ts';
	import { classColor } from '../classes.ts';
	import { skillName } from '../names.svelte.ts';
	import PlayerName from './PlayerName.svelte';
	import SkillIcon from './SkillIcon.svelte';

	let { heal }: { heal: HealPlayer[] } = $props();

	let chosen = $state<number | null>(null);
	const selected = $derived(heal.find((h) => h.actor === chosen) ?? heal[0]);
	const top = $derived(heal[0]?.heal || 1);
</script>

<section class="glass pad">
	<h2>{t('logs.heal.title')}</h2>
	{#if !heal.length}
		<p class="dim">{t('logs.heal.none')}</p>
	{:else}
		<div class="table-wrap">
			<table class="table">
				<thead>
					<tr>
						<th>{t('logs.heal.col.player')}</th>
						<th class="right">{t('logs.heal.col.heal')}</th>
						<th></th>
						<th class="right">{t('logs.heal.col.hps')}</th>
						<th class="right">{t('logs.heal.col.party')}</th>
						<th class="right">{t('logs.heal.col.regen')}</th>
					</tr>
				</thead>
				<tbody>
					{#each heal as h (h.actor)}
						<tr class:active={h.actor === selected?.actor}>
							<td>
								<button type="button" class="who" aria-pressed={h.actor === selected?.actor} onclick={() => (chosen = h.actor)}>
									<PlayerName name={h.name} cls={h.cls} size={22} />
								</button>
							</td>
							<td class="right num"><Num value={h.heal} /></td>
							<td>
								<span class="bar" aria-hidden="true">
									<span style:width="{(100 * h.heal) / top}%" style:background={classColor(h.cls)}></span>
								</span>
							</td>
							<td class="right num">{formatNumber(h.hps)}</td>
							<td class="right num"><Num value={h.party_heal} dash /></td>
							<td class="right num"><Num value={h.regen} dash /></td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	{/if}
</section>

{#if selected}
	<section class="glass pad">
		<h2>{t('logs.heal.skills', { name: selected.name })}</h2>
		<div class="table-wrap">
			<table class="table">
				<thead>
					<tr>
						<th>{t('logs.heal.col.skill')}</th>
						<th class="right">{t('logs.heal.col.amount')}</th>
						<th class="right">%</th>
						<th class="right">{t('logs.heal.col.hits')}</th>
						<th class="right">{t('logs.heal.col.crit')}</th>
					</tr>
				</thead>
				<tbody>
					{#each selected.skills as s, i (`${s.code}-${i}`)}
						<tr>
							<td><span class="skill"><SkillIcon code={s.code} size={24} /> {skillName(s.code, s.name)}</span></td>
							<td class="right num"><Num value={s.heal} /></td>
							<td class="right num">{formatPct(s.share)}</td>
							<td class="right num">{formatNumber(s.hits)}</td>
							<td class="right num">{s.crit ? formatPct(s.crit) : '–'}</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	</section>
{/if}

<style>
	h2 {
		font-size: 17px;
		margin-bottom: 14px;
	}
	tr.active td {
		background: var(--fill);
	}
	.who {
		border: 0;
		background: none;
		padding: 0;
		color: inherit;
		font: inherit;
		cursor: pointer;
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
	.skill {
		display: inline-flex;
		align-items: center;
		gap: 10px;
		font-weight: 550;
	}
</style>
