<script lang="ts">
	// Tot vier VM's naast elkaar. Sleep een VM uit de zijbalk hierheen om hem toe te voegen.
	import SplitTile from '#lib/components/SplitTile.svelte';
	import { vmStore } from '#lib/state.svelte.ts';
	import {
		addToSplit,
		canAdd,
		isVmDrag,
		MAX_SPLIT,
		parseSplit,
		splitAreas,
		VM_DRAG_TYPE
	} from '#lib/split.ts';
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';

	const ids = $derived(parseSplit(page.url.searchParams.get('vms')));
	const grid = $derived(splitAreas(ids.length));
	let dragging = $state(false);
	let note = $state<string | null>(null);

	function show(next: string[]) {
		if (next.length === 0) return goto(resolve('/machines'));
		if (next.length === 1) return goto(resolve('/machines/[id]', { id: next[0] }));
		return goto(`${resolve('/machines/split')}?vms=${next.join(',')}`);
	}

	// Eén VM over (of een kapotte link): gewoon de normale pagina van die VM.
	$effect(() => {
		if (ids.length < 2) void show(ids);
	});

	const nameOf = (id: string) => vmStore.vms.find((v) => v.id === id)?.name ?? 'Deze VM';

	function onDragOver(e: DragEvent) {
		if (!isVmDrag(e)) return;
		e.preventDefault();
		if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy';
		dragging = true;
	}
	function onDragLeave(e: DragEvent) {
		// Alleen als de muis het hele vlak verlaat (niet bij het overgaan naar een kind).
		const to = e.relatedTarget as Node | null;
		if (!to || !(e.currentTarget as Node).contains(to)) dragging = false;
	}
	function onDrop(e: DragEvent) {
		dragging = false;
		const id = e.dataTransfer?.getData(VM_DRAG_TYPE);
		if (!id) return;
		e.preventDefault();
		const why = canAdd(ids, id);
		if (why === 'present') note = `${nameOf(id)} staat er al bij.`;
		else if (why === 'full') note = `Maximaal ${MAX_SPLIT} VM's naast elkaar. Sluit er eerst een (×).`;
		else {
			note = null;
			void show(addToSplit(ids, id));
		}
	}
</script>

<svelte:head><title>Naast elkaar · VM Manager</title></svelte:head>

<div
	class="split"
	role="region"
	aria-label="VM's naast elkaar"
	ondragover={onDragOver}
	ondragleave={onDragLeave}
	ondrop={onDrop}
>
	<div class="bar">
		<strong>Naast elkaar</strong>
		<span class="muted">
			{ids.length} van {MAX_SPLIT} ·
			{ids.length < MAX_SPLIT ? 'sleep een VM uit de lijst hierheen om hem toe te voegen' : 'vol'}
		</span>
		{#if note}<span class="note" role="status">{note}</span>{/if}
	</div>

	{#if ids.length >= 2}
		<div
			class="grid"
			style:grid-template-columns="repeat({grid.cols}, minmax(0, 1fr))"
			style:grid-template-rows="repeat({grid.rows}, minmax(0, 1fr))"
		>
			{#each ids as id, i (id)}
				<div class="cell" style:grid-area={grid.areas[i]}>
					<SplitTile {id} onClose={() => show(ids.filter((x) => x !== id))} />
				</div>
			{/each}
		</div>
	{/if}

	{#if dragging}
		<div class="drop" aria-hidden="true">
			<span>{ids.length < MAX_SPLIT ? 'Loslaten om toe te voegen' : `Al ${MAX_SPLIT} VM's`}</span>
		</div>
	{/if}
</div>

<style>
	.split {
		position: relative;
		display: flex;
		flex-direction: column;
		gap: 10px;
		/* hele hoogte onder de bovenbalk (56px) en de padding van main (2 × 20px) */
		height: calc(100vh - 96px);
		min-height: 480px;
	}
	.bar {
		display: flex;
		align-items: baseline;
		gap: 10px;
		flex-wrap: wrap;
		font-size: 13px;
	}
	.muted {
		color: var(--muted);
	}
	.note {
		color: var(--warning-fg);
		background: var(--warning-bg);
		border: 1px solid var(--warning-border);
		border-radius: 999px;
		padding: 1px 10px;
		font-size: 12px;
	}
	.grid {
		flex: 1;
		min-height: 0;
		display: grid;
		gap: 10px;
	}
	.cell {
		display: flex;
		min-width: 0;
		min-height: 0;
	}
	.cell > :global(*) {
		flex: 1;
	}
	.drop {
		position: absolute;
		inset: 28px 0 0;
		display: grid;
		place-items: center;
		border: 2px dashed var(--accent);
		border-radius: var(--radius-lg);
		background: color-mix(in srgb, var(--accent-soft) 70%, transparent);
		pointer-events: none;
	}
	.drop span {
		font-weight: 600;
		color: var(--accent);
		background: var(--surface);
		padding: 8px 16px;
		border-radius: 999px;
		box-shadow: 0 4px 16px rgb(0 0 0 / 0.12);
	}
</style>
