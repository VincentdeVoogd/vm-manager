<script lang="ts">
	// VM verwijderen: eerst de voorwaarden als checklist; de knop gaat pas aan als alles
	// in orde is én je de naam van de VM exact hebt ingetypt.
	import { onMount } from 'svelte';
	import { api, ApiError } from '#lib/api.ts';
	import { canDelete, deleteConditions } from '#lib/deletion.ts';
	import type { VMDetail } from '#lib/types.ts';

	interface Props {
		vm: VMDetail;
		onDeleted: () => void;
		onClose: () => void;
	}
	let { vm, onDeleted, onClose }: Props = $props();

	let dialog: HTMLDialogElement;
	let typed = $state('');
	let working = $state(false);
	let error = $state<string | null>(null);

	const conditions = $derived(deleteConditions(vm));
	const allOk = $derived(conditions.every((c) => c.ok));
	const enabled = $derived(canDelete(vm, typed) && !working);

	onMount(() => dialog.showModal());

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		if (!enabled) return;
		working = true;
		error = null;
		try {
			await api.deleteVm(vm.id);
			dialog.close();
			onDeleted();
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		} finally {
			working = false;
		}
	}

	function cancel(event?: Event) {
		if (working) {
			event?.preventDefault();
			return;
		}
		dialog.close();
	}
</script>

<dialog bind:this={dialog} aria-labelledby="delete-title" oncancel={cancel} onclose={onClose}>
	<form onsubmit={submit} novalidate>
		<h2 id="delete-title">“{vm.name}” verwijderen</h2>
		<p class="warning">
			De VM en <strong>al zijn bestanden</strong> (schijven, snapshots) worden gewist. Dit kan niet ongedaan
			gemaakt worden.
		</p>

		<div>
			<h3>Voorwaarden</h3>
			<ul class="conditions">
				{#each conditions as c (c.label)}
					<li class:ok={c.ok}>
						<span class="mark" aria-hidden="true">{c.ok ? '✓' : '✕'}</span>
						<span>
							<span class="sr-only">{c.ok ? 'In orde:' : 'Niet in orde:'}</span>
							{c.label}
							{#if !c.ok}<span class="fix">{c.fix}</span>{/if}
						</span>
					</li>
				{/each}
			</ul>
		</div>

		{#if allOk}
			<label class="field">
				<span>Typ <strong class="mono">{vm.name}</strong> om te bevestigen</span>
				<input bind:value={typed} autocomplete="off" spellcheck="false" disabled={working} />
			</label>
		{:else}
			<p class="blocked" role="status">
				Je kan deze VM pas verwijderen als aan alle voorwaarden voldaan is.
			</p>
		{/if}

		<div aria-live="polite">
			{#if working}<p class="working">Verwijderen…</p>{/if}
		</div>
		{#if error}<p class="error" role="alert">{error}</p>{/if}

		<div class="buttons">
			<button type="button" class="btn" onclick={() => cancel()} disabled={working}>Annuleren</button>
			<button type="submit" class="btn danger-solid" disabled={!enabled}>Definitief verwijderen</button>
		</div>
	</form>
</dialog>

<style>
	dialog {
		border: 1px solid var(--border);
		border-radius: 12px;
		padding: 0;
		width: min(460px, calc(100vw - 32px));
		box-shadow: 0 20px 50px rgb(0 0 0 / 0.2);
	}
	dialog::backdrop {
		background: var(--overlay);
	}
	form {
		display: flex;
		flex-direction: column;
		gap: 14px;
		padding: 20px;
	}
	h2 {
		font-size: 17px;
		font-weight: 600;
		margin: 0;
		word-break: break-word;
	}
	h3 {
		font-size: 13px;
		font-weight: 600;
		margin: 0 0 6px;
	}
	.warning {
		font-size: 13px;
		line-height: 1.45;
		color: var(--danger);
		background: var(--error-bg);
		border: 1px solid var(--danger-border);
		border-radius: var(--radius);
		padding: 8px 10px;
		margin: 0;
	}
	.conditions {
		list-style: none;
		margin: 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 6px;
		font-size: 13px;
	}
	.conditions li {
		display: flex;
		gap: 8px;
		align-items: flex-start;
		color: var(--text);
	}
	.mark {
		flex-shrink: 0;
		width: 18px;
		height: 18px;
		border-radius: 50%;
		display: grid;
		place-items: center;
		font-size: 11px;
		font-weight: 700;
		color: #fff;
		background: var(--danger);
		margin-top: 1px;
	}
	.ok .mark {
		background: #15803d;
	}
	.fix {
		display: block;
		font-size: 12px;
		color: var(--danger);
	}
	.blocked {
		font-size: 13px;
		font-weight: 500;
		color: var(--text-2);
		margin: 0;
	}
	.field {
		display: flex;
		flex-direction: column;
		gap: 4px;
		font-size: 13px;
	}
	input {
		height: 34px;
		border: 1px solid var(--border-strong);
		border-radius: var(--radius);
		padding: 0 10px;
		font: inherit;
	}
	.mono {
		font-family: 'JetBrains Mono', monospace;
		word-break: break-all;
	}
	.working {
		font-size: 13px;
		color: var(--accent);
		margin: 0;
	}
	.error {
		font-size: 12px;
		color: var(--danger);
		margin: 0;
	}
	.buttons {
		display: flex;
		justify-content: flex-end;
		gap: 8px;
	}
	.danger-solid {
		background: var(--danger);
		border-color: var(--danger);
		color: #fff;
	}
	.danger-solid:hover:not(:disabled) {
		background: #991b1b;
	}
	.sr-only {
		position: absolute;
		width: 1px;
		height: 1px;
		overflow: hidden;
		clip: rect(0 0 0 0);
		white-space: nowrap;
	}
</style>
