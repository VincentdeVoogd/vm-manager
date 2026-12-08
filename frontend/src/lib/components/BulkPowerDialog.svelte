<script lang="ts">
	// Alle draaiende VM's uitschakelen: netjes (via VMware Tools) of geforceerd.
	import { onMount } from 'svelte';
	import { api } from '#lib/api.ts';
	import { bulkTargets, runBulk, type BulkAction, type BulkResult } from '#lib/bulk.ts';
	import { vmStore } from '#lib/state.svelte.ts';

	interface Props {
		onClose: () => void;
	}
	let { onClose }: Props = $props();

	let dialog: HTMLDialogElement;
	let working = $state<BulkAction | null>(null);
	let result = $state<{ action: BulkAction; r: BulkResult } | null>(null);

	const gentle = $derived(bulkTargets(vmStore.vms, 'shutdown'));
	const hard = $derived(bulkTargets(vmStore.vms, 'poweroff'));

	onMount(() => dialog.showModal());

	async function run(action: BulkAction) {
		working = action;
		const targets = action === 'shutdown' ? gentle : hard;
		const r = await runBulk(targets, action, (id, a) => api.power(id, a));
		working = null;
		await vmStore.refresh();
		if (r.failed.length === 0) dialog.close();
		else result = { action, r };
	}

	function cancel(event?: Event) {
		if (working) {
			event?.preventDefault();
			return;
		}
		dialog.close();
	}
</script>

<dialog bind:this={dialog} aria-labelledby="bulk-title" oncancel={cancel} onclose={onClose}>
	<div class="body">
		<h2 id="bulk-title">Alle VM's uitschakelen</h2>

		{#if result}
			<p>
				{result.r.ok.length} van {result.r.ok.length + result.r.failed.length}
				{result.action === 'shutdown' ? 'netjes afgesloten' : 'uitgezet'}. Niet gelukt:
			</p>
			<ul class="failed">
				{#each result.r.failed as f (f.name)}
					<li><strong>{f.name}</strong><span>{f.message}</span></li>
				{/each}
			</ul>
			{#if result.action === 'shutdown'}
				<p class="hint">Zonder VMware Tools kan een VM niet netjes afsluiten; gebruik dan Forceer uit.</p>
			{/if}
			<div class="buttons">
				{#if result.action === 'shutdown' && hard.length}
					<button class="btn danger" onclick={() => run('poweroff')} disabled={working !== null}>
						{working ? 'Bezig…' : `Forceer uit (${hard.length})`}
					</button>
				{/if}
				<button class="btn" onclick={() => cancel()} disabled={working !== null}>Sluiten</button>
			</div>
		{:else if hard.length === 0}
			<p>Er draait geen VM.</p>
			<div class="buttons"><button class="btn" onclick={() => cancel()}>Sluiten</button></div>
		{:else}
			<p>
				Dit geldt voor: <strong>{hard.map((v) => v.name).join(', ')}</strong>. Gesuspende VM's blijven
				zoals ze zijn.
			</p>
			<ul class="choices">
				<li>
					<strong>Netjes afsluiten</strong> — het besturingssysteem sluit zelf af, zoals de aan/uit-knop.
					Vraagt VMware Tools in de gast.
				</li>
				<li>
					<strong>Forceer uit</strong> — stekker eruit. Werk dat niet bewaard is, gaat verloren.
				</li>
			</ul>
			<div aria-live="polite">
				{#if working}<p class="working">{working === 'shutdown' ? 'Afsluiten…' : 'Uitzetten…'}</p>{/if}
			</div>
			<div class="buttons">
				<button class="btn" onclick={() => cancel()} disabled={working !== null}>Annuleren</button>
				<button class="btn danger" onclick={() => run('poweroff')} disabled={working !== null}>
					Forceer uit ({hard.length})
				</button>
				<button
					class="btn primary"
					onclick={() => run('shutdown')}
					disabled={working !== null || gentle.length === 0}
				>
					Netjes afsluiten ({gentle.length})
				</button>
			</div>
		{/if}
	</div>
</dialog>

<style>
	dialog {
		border: 1px solid var(--border);
		border-radius: 12px;
		padding: 0;
		width: min(500px, calc(100vw - 32px));
		box-shadow: 0 20px 50px rgb(0 0 0 / 0.2);
		background: var(--surface);
		color: var(--text);
	}
	dialog::backdrop {
		background: var(--overlay);
	}
	.body {
		display: flex;
		flex-direction: column;
		gap: 12px;
		padding: 20px;
		font-size: 13px;
		line-height: 1.5;
	}
	h2 {
		font-size: 17px;
		font-weight: 600;
		margin: 0;
	}
	p {
		margin: 0;
	}
	.choices,
	.failed {
		margin: 0;
		padding-left: 18px;
		display: flex;
		flex-direction: column;
		gap: 6px;
		color: var(--text-2);
	}
	.failed li {
		display: flex;
		flex-direction: column;
	}
	.failed span,
	.hint {
		color: var(--muted);
		font-size: 12px;
	}
	.working {
		color: var(--accent);
	}
	.buttons {
		display: flex;
		justify-content: flex-end;
		gap: 8px;
		flex-wrap: wrap;
	}
</style>
