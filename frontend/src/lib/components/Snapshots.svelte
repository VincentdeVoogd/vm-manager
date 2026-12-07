<script lang="ts">
	// Snapshot-tijdlijn van één VM: boom met datum, "Je bent hier", aanmaken, terugzetten
	// en verwijderen. Alles via de backend (vmrun); hier alleen weergave en bevestiging.
	import { api, ApiError } from '#lib/api.ts';
	import { formatSnapshotDate, snapshotNameError, snapshotRows } from '#lib/snapshots.ts';
	import type { Snapshot, SnapshotList, VMDetail } from '#lib/types.ts';

	interface Props {
		vm: VMDetail;
		busy: boolean;
		onChanged: () => Promise<void>;
	}
	let { vm, busy, onChanged }: Props = $props();

	let list = $state<SnapshotList | null>(null);
	let loadError = $state<string | null>(null);
	let actionError = $state<string | null>(null);
	let working = $state<string | null>(null);
	let newName = $state('');
	let touched = $state(false);
	let loadSeq = 0;

	const vmId = $derived(vm.id);
	const running = $derived(vm.power_state === 'on' || vm.power_state === 'paused');
	const rows = $derived(list ? snapshotRows(list.snapshots) : []);
	const nameError = $derived(touched ? snapshotNameError(newName, list?.snapshots ?? []) : null);
	const pending = $derived(list?.pending ?? null);
	const disabled = $derived(working !== null || busy || pending !== null);

	/** Nieuwe lijst tonen; een fout van een achtergrond-snapshot komt maar één keer mee. */
	function show(result: SnapshotList) {
		list = result;
		if (result.background_error) actionError = result.background_error;
	}

	async function load(id: string) {
		const seq = ++loadSeq;
		try {
			const result = await api.listSnapshots(id);
			if (seq !== loadSeq) return;
			show(result);
			loadError = null;
		} catch (e) {
			if (seq !== loadSeq) return;
			loadError = e instanceof ApiError ? e.message : String(e);
		}
	}

	$effect(() => {
		const id = vmId;
		list = null;
		actionError = null;
		newName = '';
		touched = false;
		load(id);
	});

	// Zolang VMware het geheugen van een snapshot wegschrijft: elke 3 s opnieuw kijken.
	$effect(() => {
		if (!pending) return;
		const id = vmId;
		const timer = setInterval(() => load(id), 3000);
		return () => clearInterval(timer);
	});

	const startedLabel = $derived(
		pending
			? new Date(pending.started).toLocaleTimeString('nl-BE', {
					hour: '2-digit',
					minute: '2-digit'
				})
			: ''
	);

	async function act(label: string, fn: () => Promise<SnapshotList>, refreshVm = false) {
		working = label;
		actionError = null;
		try {
			show(await fn());
			if (refreshVm) await onChanged();
		} catch (e) {
			actionError = e instanceof ApiError ? e.message : String(e);
			await load(vm.id);
		} finally {
			working = null;
		}
	}

	async function create(event: SubmitEvent) {
		event.preventDefault();
		touched = true;
		if (!list || snapshotNameError(newName, list.snapshots)) return;
		const name = newName;
		await act('Snapshot maken…', () => api.createSnapshot(vm.id, name));
		if (!actionError) {
			newName = '';
			touched = false;
		}
	}

	function revert(s: Snapshot) {
		const msg =
			`Terugzetten naar "${s.name}"?\n\n` +
			'Alle wijzigingen sinds die snapshot gaan verloren' +
			(running ? ', en de VM draait nu.' : '.') +
			' Dit kan niet ongedaan gemaakt worden.\n\n' +
			'Tip: wil je de huidige toestand bewaren, maak dan eerst een snapshot.';
		if (!window.confirm(msg)) return;
		act(`Terugzetten naar "${s.name}"…`, () => api.revertSnapshot(vm.id, s.id), true);
	}

	function remove(s: Snapshot, childCount: number) {
		const msg =
			`Snapshot "${s.name}" verwijderen?\n\n` +
			'De VM blijft zoals hij nu is; VMware voegt de schijfwijzigingen samen ' +
			'(dat kan even duren).' +
			(childCount
				? `\nDe ${childCount} onderliggende snapshot${childCount > 1 ? 's blijven' : ' blijft'} bestaan.`
				: '');
		if (!window.confirm(msg)) return;
		act(`"${s.name}" verwijderen…`, () => api.deleteSnapshot(vm.id, s.id));
	}
</script>

<section class="card snaps" aria-labelledby="snap-title">
	<h2 id="snap-title">Snapshots</h2>

	{#if loadError && !list}
		<p class="error" role="alert">{loadError}</p>
	{:else if !list}
		<p class="muted">Laden…</p>
	{:else if !list.supported}
		<p class="muted">
			Versleutelde VM: beheer snapshots in VMware Workstation zelf (VM → Snapshot).
		</p>
	{:else}
		<form class="create" onsubmit={create} novalidate>
			<label for="snap-name" class="sr-only">Naam van de nieuwe snapshot</label>
			<input
				id="snap-name"
				placeholder="Naam, bv. Voor de aanval"
				maxlength="80"
				autocomplete="off"
				bind:value={newName}
				oninput={() => (touched = newName.length > 0)}
				aria-invalid={nameError ? 'true' : undefined}
				aria-describedby={nameError ? 'snap-name-error' : undefined}
				{disabled}
			/>
			<button class="btn primary small" type="submit" {disabled}>Snapshot maken</button>
		</form>
		{#if nameError}<p id="snap-name-error" class="field-error">{nameError}</p>{/if}

		<div aria-live="polite">
			{#if working}<p class="working">{working}</p>{/if}
			{#if pending}
				<p class="pending">
					<span class="spinner" aria-hidden="true"></span>
					<span>
						<strong>Snapshot “{pending.name}” is gemaakt.</strong> VMware schrijft nog het geheugen
						van de VM weg (sinds {startedLabel}, kan enkele minuten duren). De VM blijft bruikbaar;
						andere acties op deze VM wachten tot dit klaar is.
					</span>
				</p>
			{/if}
		</div>
		{#if actionError}<p class="error" role="alert">{actionError}</p>{/if}

		{#if rows.length === 0}
			<p class="muted">Nog geen snapshots.</p>
		{:else}
			<ol class="tree">
				{#each rows as { snapshot: s, depth, childCount } (s.id)}
					<li class="node" class:current={s.is_current} style:--depth={depth}>
						<div class="node-head">
							<span class="dot" aria-hidden="true"></span>
							<span class="name">{s.name}</span>
							{#if s.is_current}<span class="here">Je bent hier</span>{/if}
						</div>
						<div class="meta">
							{formatSnapshotDate(s.created)}{s.with_memory ? ' · met geheugen (VM stond aan)' : ''}
						</div>
						{#if s.description}<div class="desc">{s.description}</div>{/if}
						{#if s.used_by_clones.length}
							<div class="clones" id="snap-clones-{s.id}">
								Gebruikt door gekoppelde kloon: {s.used_by_clones.join(', ')}
							</div>
						{/if}
						<div class="node-actions">
							{#if s.actionable}
								<button class="link" {disabled} onclick={() => revert(s)}>Terugzetten</button>
								<button
									class="link danger"
									disabled={disabled || s.used_by_clones.length > 0}
									title={s.used_by_clones.length
										? 'Nodig voor gekoppelde klonen: verwijder eerst die klonen'
										: undefined}
									aria-describedby={s.used_by_clones.length ? `snap-clones-${s.id}` : undefined}
									onclick={() => remove(s, childCount)}>Verwijderen</button
								>
							{:else}
								<span class="muted small">Niet te beheren hier: '/' in de naam (hernoem in VMware)</span>
							{/if}
						</div>
					</li>
				{/each}
			</ol>
		{/if}
	{/if}
</section>

<style>
	.snaps {
		padding: 16px;
		display: flex;
		flex-direction: column;
		gap: 10px;
	}
	h2 {
		font-size: 15px;
		font-weight: 600;
		margin: 0;
	}
	.create {
		display: flex;
		gap: 8px;
	}
	.create input {
		flex: 1;
		min-width: 0;
		height: 32px;
		border: 1px solid var(--border-strong);
		border-radius: var(--radius);
		padding: 0 10px;
		font: inherit;
		font-size: 13px;
	}
	.create input[aria-invalid='true'] {
		border-color: var(--danger);
	}
	.field-error,
	.error {
		color: var(--danger);
		font-size: 12px;
		margin: 0;
	}
	.working {
		font-size: 12px;
		color: var(--accent);
		margin: 0;
	}
	.pending {
		display: flex;
		gap: 8px;
		align-items: flex-start;
		font-size: 12px;
		line-height: 1.45;
		color: var(--text-2);
		background: var(--accent-soft);
		border-radius: var(--radius);
		padding: 8px 10px;
		margin: 0;
	}
	.spinner {
		flex-shrink: 0;
		width: 12px;
		height: 12px;
		margin-top: 2px;
		border: 2px solid var(--info-border);
		border-top-color: var(--accent);
		border-radius: 50%;
		animation: spin 0.9s linear infinite;
	}
	@media (prefers-reduced-motion: reduce) {
		.spinner {
			animation: none;
		}
	}
	@keyframes spin {
		to {
			transform: rotate(360deg);
		}
	}
	.muted {
		color: var(--muted);
		font-size: 13px;
		margin: 0;
	}
	.small {
		font-size: 12px;
	}
	.tree {
		list-style: none;
		margin: 0;
		padding: 0;
		display: flex;
		flex-direction: column;
	}
	.node {
		position: relative;
		padding: 8px 8px 8px calc(20px + var(--depth) * 16px);
		border-radius: var(--radius);
	}
	.node.current {
		background: var(--accent-soft);
	}
	.node-head {
		display: flex;
		align-items: center;
		gap: 8px;
		flex-wrap: wrap;
	}
	.dot {
		position: absolute;
		left: calc(6px + var(--depth) * 16px);
		top: 13px;
		width: 8px;
		height: 8px;
		border-radius: 50%;
		background: var(--border-strong);
	}
	.current .dot {
		background: var(--accent-bg);
	}
	.name {
		font-size: 13px;
		font-weight: 600;
		word-break: break-word;
	}
	.here {
		font-size: 11px;
		font-weight: 600;
		color: #fff;
		background: var(--accent-bg);
		border-radius: 999px;
		padding: 1px 7px;
	}
	.meta,
	.desc {
		font-size: 12px;
		color: var(--muted);
	}
	.clones {
		font-size: 12px;
		color: var(--tag-fg);
	}
	.node-actions {
		display: flex;
		gap: 12px;
		margin-top: 2px;
	}
	.link {
		background: none;
		border: 0;
		padding: 0;
		font: inherit;
		font-size: 12px;
		font-weight: 500;
		color: var(--accent);
		cursor: pointer;
	}
	.link.danger {
		color: var(--danger);
	}
	.link:disabled {
		opacity: 0.5;
		cursor: not-allowed;
	}
	.link:hover:not(:disabled) {
		text-decoration: underline;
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
