<script lang="ts">
	// Command palette (Ctrl+K): zoek een VM of een actie en voer ze uit met het toetsenbord.
	// Toegankelijk volgens het ARIA-combobox-patroon: de focus blijft in het zoekveld,
	// ↑/↓ verplaatst de selectie (aria-activedescendant), Enter voert uit, Esc sluit.
	import { onMount, tick } from 'svelte';
	import { api, ApiError } from '#lib/api.ts';
	import { ACTION_BUSY } from '#lib/format.ts';
	import { buildCommands, filterCommands, type Command } from '#lib/palette.ts';
	import { vmStore } from '#lib/state.svelte.ts';
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';

	interface Props {
		onClose: () => void;
	}
	let { onClose }: Props = $props();

	let dialog: HTMLDialogElement;
	let input: HTMLInputElement;
	let listEl: HTMLUListElement | undefined = $state();
	let query = $state('');
	let active = $state(0);
	let working = $state<string | null>(null);
	let error = $state<string | null>(null);

	const results = $derived(filterCommands(buildCommands(vmStore.vms), query));
	const activeCommand = $derived(results[active] as Command | undefined);

	onMount(() => {
		dialog.showModal();
		input.focus();
	});

	// Nieuwe zoekterm: selectie terug naar boven.
	$effect(() => {
		void query;
		active = 0;
	});

	async function scrollIntoView() {
		await tick();
		listEl?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' });
	}

	function onKeydown(e: KeyboardEvent) {
		if (working) return;
		if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
			e.preventDefault();
			if (results.length === 0) return;
			const step = e.key === 'ArrowDown' ? 1 : -1;
			active = (active + step + results.length) % results.length;
			scrollIntoView();
		} else if (e.key === 'Home' && e.ctrlKey) {
			active = 0;
			scrollIntoView();
		} else if (e.key === 'Enter') {
			e.preventDefault();
			if (activeCommand) execute(activeCommand);
		}
	}

	async function execute(command: Command) {
		const run = command.run;
		error = null;
		if (run.kind === 'goto') {
			close();
			// Paden komen uit buildCommands: '/machines', '/networks' of '/machines/<id>'.
			const [, section, id] = run.path.split('/');
			if (section === 'networks') await goto(resolve('/networks'));
			else if (id) await goto(resolve('/machines/[id]', { id }));
			else await goto(resolve('/machines'));
			return;
		}
		if (run.kind === 'refresh') {
			working = 'Vernieuwen…';
			await vmStore.refresh();
			working = null;
			close();
			return;
		}
		if (run.confirm && !window.confirm(run.confirm)) return;
		working = ACTION_BUSY[run.action];
		try {
			vmStore.update(await api.power(run.vmId, run.action, run.gui));
			close();
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		} finally {
			working = null;
		}
	}

	function close() {
		dialog.close();
	}

	function onCancel(e: Event) {
		if (working) e.preventDefault(); // niet sluiten terwijl een actie loopt
	}

	// Klik op de achtergrond (buiten het paneel) sluit ook.
	function onDialogClick(e: MouseEvent) {
		if (e.target === dialog && !working) close();
	}
</script>

<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_noninteractive_element_interactions -->
<dialog
	bind:this={dialog}
	aria-label="Command palette"
	oncancel={onCancel}
	onclose={onClose}
	onclick={onDialogClick}
>
	<div class="panel">
		<div class="search">
			<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"
				><circle cx="11" cy="11" r="7"></circle><path d="m20 20-3.5-3.5"></path></svg
			>
			<input
				bind:this={input}
				bind:value={query}
				onkeydown={onKeydown}
				role="combobox"
				aria-expanded="true"
				aria-controls="palette-list"
				aria-activedescendant={activeCommand ? `cmd-${activeCommand.id}` : undefined}
				aria-autocomplete="list"
				aria-label="Zoek een VM of actie"
				placeholder="Zoek een VM of actie… (bv. “start kali”)"
				autocomplete="off"
				spellcheck="false"
				disabled={working !== null}
			/>
			<kbd>Esc</kbd>
		</div>

		<div aria-live="polite" class="status">
			{#if working}<p class="working">{working}</p>{/if}
		</div>
		{#if error}<p class="error" role="alert">{error}</p>{/if}

		<ul id="palette-list" role="listbox" aria-label="Resultaten" bind:this={listEl}>
			{#each results as c, i (c.id)}
				{#if i === 0 || results[i - 1].group !== c.group}
					<li role="presentation" class="group">{c.group}</li>
				{/if}
				<!-- svelte-ignore a11y_click_events_have_key_events -->
				<li
					id="cmd-{c.id}"
					role="option"
					aria-selected={i === active}
					class:active={i === active}
					onclick={() => execute(c)}
					onmousemove={() => (active = i)}
				>
					<span class="label">{c.label}</span>
					{#if c.hint}<span class="hint">{c.hint}</span>{/if}
				</li>
			{:else}
				<li role="presentation" class="empty">Niets gevonden voor “{query}”.</li>
			{/each}
		</ul>

		<div class="foot" aria-hidden="true">
			<span><kbd>↑</kbd><kbd>↓</kbd> kiezen</span>
			<span><kbd>Enter</kbd> uitvoeren</span>
			<span><kbd>Esc</kbd> sluiten</span>
		</div>
	</div>
</dialog>

<style>
	dialog {
		border: 0;
		padding: 0;
		background: transparent;
		margin: 12vh auto auto;
		width: min(600px, calc(100vw - 32px));
		max-height: 70vh;
		overflow: visible;
	}
	dialog::backdrop {
		background: rgb(15 23 42 / 0.4);
	}
	.panel {
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: 12px;
		box-shadow: 0 24px 60px rgb(0 0 0 / 0.25);
		display: flex;
		flex-direction: column;
		max-height: 70vh;
		overflow: hidden;
	}
	.search {
		display: flex;
		align-items: center;
		gap: 10px;
		padding: 0 16px;
		height: 52px;
		border-bottom: 1px solid var(--border);
		color: var(--subtle);
	}
	.search input {
		flex: 1;
		min-width: 0;
		border: 0;
		outline: 0;
		font: inherit;
		font-size: 15px;
		color: var(--text);
		background: transparent;
	}
	.status:empty {
		display: none;
	}
	.working,
	.error {
		margin: 0;
		padding: 8px 16px;
		font-size: 13px;
	}
	.working {
		color: var(--accent);
	}
	.error {
		color: var(--danger);
		border-bottom: 1px solid var(--border);
	}
	ul {
		list-style: none;
		margin: 0;
		padding: 6px;
		overflow-y: auto;
		flex: 1;
	}
	.group {
		font-size: 11px;
		font-weight: 600;
		letter-spacing: 0.06em;
		text-transform: uppercase;
		color: var(--subtle);
		padding: 10px 10px 4px;
	}
	[role='option'] {
		display: flex;
		align-items: center;
		gap: 12px;
		padding: 8px 10px;
		border-radius: var(--radius);
		cursor: pointer;
		font-size: 14px;
	}
	[role='option'].active {
		background: var(--accent-soft);
		color: var(--accent);
	}
	.label {
		flex: 1;
		min-width: 0;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.hint {
		font-size: 12px;
		color: var(--muted);
		flex-shrink: 0;
	}
	.empty {
		padding: 16px 10px;
		color: var(--muted);
		font-size: 14px;
	}
	.foot {
		display: flex;
		gap: 16px;
		padding: 8px 16px;
		border-top: 1px solid var(--border);
		font-size: 12px;
		color: var(--muted);
	}
	kbd {
		font-family: var(--font);
		font-size: 11px;
		border: 1px solid var(--border-strong);
		border-radius: 4px;
		padding: 1px 5px;
		margin-right: 3px;
		color: var(--muted);
	}
</style>
