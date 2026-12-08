<script lang="ts">
	// Eén VM in de weergave "naast elkaar": kleine kop met status en acties, daaronder de console.
	import { api, ApiError } from '#lib/api.ts';
	import Console from '#lib/components/Console.svelte';
	import { ACTION_BUSY, actionsFor, POWER_COLOR, POWER_LABEL, type ActionButton } from '#lib/format.ts';
	import { vmStore } from '#lib/state.svelte.ts';
	import type { VMDetail } from '#lib/types.ts';
	import { resolve } from '$app/paths';

	interface Props {
		id: string;
		onClose: () => void;
	}
	let { id, onClose }: Props = $props();

	let vm = $state<VMDetail | null>(null);
	let error = $state<string | null>(null);
	let busy = $state<string | null>(null);

	async function load(vmId: string) {
		try {
			const detail = await api.getVm(vmId);
			if (vmId !== id) return;
			vm = detail;
			error = null;
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		}
	}

	$effect(() => {
		vm = null;
		void load(id);
	});

	// Live status: aan/uit van buitenaf (zijbalk, "Alles uit", Workstation) → opnieuw laden.
	$effect(() => {
		const live = vmStore.vms.find((v) => v.id === id);
		if (vm && live && !busy && live.power_state !== vm.power_state) void load(id);
	});

	async function run(button: ActionButton) {
		if (!vm || busy) return;
		if (button.confirm && !window.confirm(button.confirm)) return;
		busy = ACTION_BUSY[button.action];
		error = null;
		try {
			vmStore.update(await api.power(vm.id, button.action, button.gui ?? false));
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		} finally {
			busy = null;
			await load(id);
		}
	}

	// In de smalle kop alleen aan/uit: starten/hervatten, afsluiten, forceer uit.
	const TILE_ACTIONS = new Set(['start', 'resume', 'shutdown', 'poweroff']);
	const buttons = $derived(
		vm ? actionsFor(vm.power_state).filter((b) => !b.gui && TILE_ACTIONS.has(b.action)) : []
	);
</script>

<div class="tile">
	<div class="tile-head">
		{#if vm}
			<span class="dot" style:background={POWER_COLOR[vm.power_state].dot} title={POWER_LABEL[vm.power_state]}></span>
			<a class="name" href={resolve('/machines/[id]', { id })} title="Open {vm.name} met alle details">{vm.name}</a>
			<span class="state" style:color={POWER_COLOR[vm.power_state].text}>{busy ?? POWER_LABEL[vm.power_state]}</span>
			<span class="spacer"></span>
			{#each buttons as b (b.label)}
				<button class="btn small {b.variant}" disabled={busy !== null} onclick={() => run(b)}>{b.label}</button>
			{/each}
		{:else}
			<span class="name muted">{error ? 'Fout' : 'Laden…'}</span>
			<span class="spacer"></span>
		{/if}
		<button class="close" type="button" onclick={onClose} aria-label="Uit deze weergave halen" title="Uit deze weergave halen"
			>×</button
		>
	</div>
	{#if error}<div class="tile-error" role="alert">{error}</div>{/if}
	<div class="tile-body">
		{#if vm}
			<Console {vm} busy={busy !== null} onAction={run} onChanged={() => load(id)} fill />
		{/if}
	</div>
</div>

<style>
	.tile {
		display: flex;
		flex-direction: column;
		min-width: 0;
		min-height: 0;
		border: 1px solid var(--border);
		border-radius: var(--radius-lg);
		background: var(--surface);
		overflow: hidden;
	}
	.tile-head {
		display: flex;
		align-items: center;
		gap: 8px;
		padding: 6px 8px 6px 12px;
		border-bottom: 1px solid var(--border);
		min-height: 40px;
	}
	.dot {
		width: 9px;
		height: 9px;
		border-radius: 50%;
		flex-shrink: 0;
	}
	.name {
		font-weight: 600;
		font-size: 14px;
		color: var(--text);
		text-decoration: none;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		min-width: 0;
	}
	a.name:hover {
		color: var(--accent);
		text-decoration: underline;
	}
	.state {
		font-size: 12px;
		font-weight: 500;
		white-space: nowrap;
	}
	.muted {
		color: var(--muted);
	}
	.spacer {
		flex: 1;
	}
	.close {
		width: 28px;
		height: 28px;
		flex-shrink: 0;
		border: 0;
		border-radius: var(--radius);
		background: none;
		color: var(--muted);
		font-size: 20px;
		line-height: 1;
		cursor: pointer;
	}
	.close:hover {
		background: var(--surface-2);
		color: var(--text);
	}
	.close:focus-visible {
		outline: 2px solid var(--accent);
	}
	.tile-error {
		font-size: 12px;
		padding: 6px 12px;
		background: var(--error-bg);
		color: var(--error-fg);
	}
	.tile-body {
		flex: 1;
		min-height: 0;
		display: flex;
	}
	.tile-body :global(.console) {
		border-radius: 0;
		border: 0;
	}
</style>
