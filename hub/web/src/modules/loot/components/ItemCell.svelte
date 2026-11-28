<!-- Gegenstand in der Beute: Symbol + Name in der Farbe der Seltenheit. Unbekannte Gegenstände
     (noch kein Name aus den Spieldaten) zeigen die Nummer, ohne Symbol. Farben: modules/logs/grades.ts,
     leicht zur Textfarbe gemischt, damit auch Gold im hellen Thema lesbar bleibt. -->
<script lang="ts">
	import { t } from '#lib/i18n.svelte.ts';
	import { gradeColor } from '#modules/logs/grades.ts';

	let { id, name, icon, grade }: { id: number; name: string | null; icon: string | null; grade: string | null } = $props();
	const label = $derived(name ?? t('loot.item', { id }));
</script>

<span class="item">
	{#if icon}<img src={icon} alt={label} width="28" height="28" loading="lazy" referrerpolicy="no-referrer" />{/if}
	<span class="name" style:--grade={gradeColor(grade, 'var(--text)')}>{label}</span>
</span>

<style>
	.item {
		display: inline-flex;
		align-items: center;
		gap: 8px;
		vertical-align: middle;
	}
	img {
		flex: none;
		border-radius: var(--radius-sm);
		background: var(--fill);
	}
	.name {
		color: color-mix(in srgb, var(--grade) 78%, var(--text));
		font-weight: 500;
	}
</style>
