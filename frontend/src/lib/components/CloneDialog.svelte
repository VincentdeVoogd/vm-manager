<script lang="ts">
	// Kloon maken: naam, gekoppeld of volledig, en vanaf welke snapshot.
	// Native <dialog> met showModal(): focus blijft in de dialoog en Esc sluit hem.
	import { onMount } from 'svelte';
	import { api, ApiError } from '#lib/api.ts';
	import { cloneNameError, defaultCloneSnapshot, suggestCloneName } from '#lib/clones.ts';
	import { formatSnapshotDate, snapshotRows } from '#lib/snapshots.ts';
	import type { CloneType, Snapshot, VMDetail } from '#lib/types.ts';

	interface Props {
		vm: VMDetail;
		existingNames: string[];
		onCreated: (clone: VMDetail) => void;
		onClose: () => void;
	}
	let { vm, existingNames, onCreated, onClose }: Props = $props();

	let dialog: HTMLDialogElement;
	let snapshots = $state<Snapshot[] | null>(null);
	let loadError = $state<string | null>(null);
	let name = $state('');
	let type = $state<CloneType>('linked');
	// '' = huidige toestand (alleen bij volledig en VM uit)
	let snapshotId = $state('');
	let touched = $state(false);
	let working = $state(false);
	let error = $state<string | null>(null);

	const vmOff = $derived(vm.power_state === 'off');
	const usable = $derived(
		snapshots ? snapshotRows(snapshots).filter((r) => r.snapshot.actionable) : []
	);
	const nameError = $derived(touched ? cloneNameError(name, existingNames) : null);
	const snapshotError = $derived(
		snapshotId === ''
			? type === 'linked'
				? 'Een gekoppelde kloon heeft een snapshot nodig.'
				: !vmOff
					? 'Zet de VM eerst uit om de huidige toestand te klonen, of kies een snapshot.'
					: null
			: null
	);

	onMount(() => {
		dialog.showModal();
		name = suggestCloneName(vm.name, existingNames);
		api
			.listSnapshots(vm.id)
			.then((list) => {
				snapshots = list.snapshots;
				snapshotId = defaultCloneSnapshot(list.snapshots) ?? '';
				if (!snapshotId) type = 'full';
			})
			.catch((e) => (loadError = e instanceof ApiError ? e.message : String(e)));
	});

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		touched = true;
		if (cloneNameError(name, existingNames) || snapshotError || working) return;
		working = true;
		error = null;
		try {
			const clone = await api.cloneVm(vm.id, {
				name,
				type,
				snapshot_id: snapshotId || null
			});
			dialog.close();
			onCreated(clone);
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		} finally {
			working = false;
		}
	}

	function cancel(event?: Event) {
		// Tijdens het klonen niet sluiten: dan weet je niet of hij gelukt is.
		if (working) {
			event?.preventDefault();
			return;
		}
		dialog.close();
	}
</script>

<dialog
	bind:this={dialog}
	aria-labelledby="clone-title"
	oncancel={cancel}
	onclose={onClose}
>
	<form onsubmit={submit} novalidate>
		<h2 id="clone-title">“{vm.name}” klonen</h2>

		<label class="field">
			<span>Naam van de kloon</span>
			<input
				bind:value={name}
				oninput={() => (touched = true)}
				maxlength="64"
				autocomplete="off"
				aria-invalid={nameError ? 'true' : undefined}
				aria-describedby="clone-name-hint"
				disabled={working}
			/>
			{#if nameError}
				<span id="clone-name-hint" class="field-error">{nameError}</span>
			{:else}
				<span id="clone-name-hint" class="hint">Wordt ook de mapnaam, naast de map van “{vm.name}”.</span>
			{/if}
		</label>

		<fieldset disabled={working}>
			<legend>Soort kloon</legend>
			<label class="choice">
				<input type="radio" bind:group={type} value="linked" />
				<span>
					<strong>Gekoppeld</strong> — klaar in een seconde, neemt weinig plaats. Deelt de schijf van
					de snapshot: die snapshot kan je daarna niet meer verwijderen.
				</span>
			</label>
			<label class="choice">
				<input type="radio" bind:group={type} value="full" />
				<span>
					<strong>Volledig</strong> — onafhankelijke kopie van de hele schijf. Duurt langer (minuten
					bij een grote VM).
				</span>
			</label>
		</fieldset>

		<label class="field">
			<span>Vanaf</span>
			{#if loadError}
				<span class="field-error">Snapshots laden mislukt: {loadError}</span>
			{:else if !snapshots}
				<span class="hint">Snapshots laden…</span>
			{:else}
				<select bind:value={snapshotId} disabled={working}>
					{#each usable as { snapshot: s, depth } (s.id)}
						<option value={s.id}
							>{'  '.repeat(depth)}{s.name}{s.is_current ? ' (huidig)' : ''} · {formatSnapshotDate(
								s.created
							)}</option
						>
					{/each}
					<option value="">Huidige toestand (geen snapshot, VM moet uit staan)</option>
				</select>
				{#if snapshotError}<span class="field-error">{snapshotError}</span>{/if}
			{/if}
		</label>

		<p class="hint">
			De kloon krijgt een eigen VNC-poort en -wachtwoord; VMware geeft hem bij de eerste start een
			eigen MAC-adres.
		</p>

		<div aria-live="polite">
			{#if working}<p class="working">
					{type === 'full' ? 'Volledige kopie maken… dit kan even duren.' : 'Kloon maken…'}
				</p>{/if}
		</div>
		{#if error}<p class="field-error" role="alert">{error}</p>{/if}

		<div class="buttons">
			<button type="button" class="btn" onclick={() => cancel()} disabled={working}>Annuleren</button>
			<button type="submit" class="btn primary" disabled={working || !snapshots}>Kloon maken</button>
		</div>
	</form>
</dialog>

<style>
	dialog {
		border: 1px solid var(--border);
		border-radius: 12px;
		padding: 0;
		width: min(480px, calc(100vw - 32px));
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
	.field {
		display: flex;
		flex-direction: column;
		gap: 4px;
		font-size: 13px;
		font-weight: 500;
	}
	input:not([type='radio']),
	select {
		height: 34px;
		border: 1px solid var(--border-strong);
		border-radius: var(--radius);
		padding: 0 10px;
		font: inherit;
		font-weight: 400;
		background: var(--surface);
	}
	input[aria-invalid='true'] {
		border-color: var(--danger);
	}
	fieldset {
		border: 0;
		padding: 0;
		margin: 0;
		display: flex;
		flex-direction: column;
		gap: 8px;
	}
	legend {
		font-size: 13px;
		font-weight: 500;
		margin-bottom: 6px;
	}
	.choice {
		display: flex;
		gap: 8px;
		align-items: flex-start;
		font-size: 13px;
		line-height: 1.45;
		color: var(--text-2);
		border: 1px solid var(--border);
		border-radius: var(--radius);
		padding: 8px 10px;
		cursor: pointer;
	}
	.choice:has(input:checked) {
		border-color: var(--accent);
		background: var(--accent-soft);
	}
	.choice input {
		margin-top: 3px;
	}
	.hint {
		font-size: 12px;
		font-weight: 400;
		color: var(--muted);
		margin: 0;
	}
	.field-error {
		font-size: 12px;
		font-weight: 400;
		color: var(--danger);
		margin: 0;
	}
	.working {
		font-size: 13px;
		color: var(--accent);
		margin: 0;
	}
	.buttons {
		display: flex;
		justify-content: flex-end;
		gap: 8px;
	}
</style>
