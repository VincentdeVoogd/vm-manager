<script lang="ts">
	// Instellingen van een VM: vCPU's, geheugen, netwerkadapters en ISO.
	// VM uit: alles (de backend maakt eerst een backup van de .vmx).
	// VM draait: alleen het netwerk van een adapter wisselen, naar netwerken die VMware live
	// kan wisselen (settings.live_networks); VMware past dan zelf de .vmx aan.
	import { onMount } from 'svelte';
	import { api, ApiError } from '#lib/api.ts';
	import {
		cpuOptions,
		isDirty,
		isoError,
		memoryLabel,
		memoryOptions,
		networkChoices,
		networkOption,
		settingsWarnings
	} from '#lib/vmSettings.ts';
	import type { Network, VMDetail, VMSettings } from '#lib/types.ts';

	interface Props {
		vm: VMDetail;
		onSaved: (vm: VMDetail) => void;
		onClose: () => void;
	}
	let { vm, onSaved, onClose }: Props = $props();

	let dialog: HTMLDialogElement;
	let original = $state<VMSettings | null>(null);
	let edited = $state<VMSettings | null>(null);
	let networks = $state<Network[]>([]);
	let hostTotalMb = $state<number | null>(null);
	let loadError = $state<string | null>(null);
	let working = $state(false);
	let error = $state<string | null>(null);

	const choices = $derived(networkChoices(networks));
	const isoProblem = $derived(edited ? isoError(edited.iso_path) : null);
	const warnings = $derived(edited ? settingsWarnings(edited, hostTotalMb) : []);
	const dirty = $derived(original && edited ? isDirty(original, edited) : false);
	const live = $derived(original?.live_networks ?? null);

	onMount(() => {
		dialog.showModal();
		Promise.all([api.getSettings(vm.id), api.listNetworks()])
			.then(([settings, nets]) => {
				original = settings;
				edited = structuredClone(settings);
				networks = nets;
			})
			.catch((e) => (loadError = e instanceof ApiError ? e.message : String(e)));
		api.getHost().then(
			(h) => (hostTotalMb = h.memory?.total_mb ?? null),
			() => {}
		);
	});

	function adapterName(index: number | null, position: number): string {
		return index === null ? `Nieuwe adapter ${position + 1}` : `Adapter ${index + 1}`;
	}

	function addAdapter() {
		if (!edited) return;
		const fallback = choices.find((n) => n.type === 'nat') ?? choices[0];
		edited.adapters.push({
			index: null,
			network_id: fallback?.id ?? 'vmnet8',
			connected_at_power_on: true
		});
	}

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		if (!edited || isoProblem || working) return;
		working = true;
		error = null;
		try {
			const iso = edited.iso_path?.trim() || null;
			const saved = await api.updateSettings(vm.id, { ...edited, iso_path: iso });
			dialog.close();
			onSaved(saved);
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

<dialog bind:this={dialog} aria-labelledby="settings-title" oncancel={cancel} onclose={onClose}>
	<form onsubmit={submit} novalidate>
		<h2 id="settings-title">Instellingen van “{vm.name}”</h2>

		{#if loadError}
			<p class="field-error" role="alert">{loadError}</p>
		{:else if !edited}
			<p class="hint">Instellingen laden…</p>
		{:else}
			{#if live}
				<p class="live-note" role="note">
					<strong>De VM draait.</strong> Je kunt nu alleen een adapter naar een ander netwerk verplaatsen;
					VMware verbindt hem binnen enkele seconden opnieuw. Interne VMnets zonder host-adapter en LAN
					segments kunnen pas als de VM uit staat.
				</p>
			{/if}
			<div class="row">
				<label class="field">
					<span>Processors (vCPU)</span>
					<select bind:value={edited.cpus} disabled={working || !!live}>
						{#each cpuOptions(original?.cpus ?? 1) as n (n)}
							<option value={n}>{n}</option>
						{/each}
					</select>
				</label>
				<label class="field">
					<span>Geheugen</span>
					<select bind:value={edited.memory_mb} disabled={working || !!live}>
						{#each memoryOptions(original?.memory_mb ?? 1024) as mb (mb)}
							<option value={mb}>{memoryLabel(mb)}</option>
						{/each}
					</select>
				</label>
			</div>

			<fieldset disabled={working}>
				<legend>Netwerkadapters</legend>
				{#each edited.adapters as adapter, i (adapter.index ?? `nieuw-${i}`)}
					<div class="adapter">
						<label class="field grow">
							<span>{adapterName(adapter.index, i)}</span>
							<select bind:value={adapter.network_id}>
								{#if !choices.some((n) => n.id === adapter.network_id)}
									<option value={adapter.network_id}>{adapter.network_id} (onbekend)</option>
								{/if}
								{#each choices as n (n.id)}
									{@const blocked = !!live && !live.includes(n.id) && n.id !== original?.adapters[i]?.network_id}
									<option value={n.id} disabled={blocked}
										>{networkOption(n)}{blocked ? ' — VM moet uit' : ''}</option
									>
								{/each}
							</select>
						</label>
						<label class="check">
							<input type="checkbox" bind:checked={adapter.connected_at_power_on} disabled={!!live} />
							Verbonden bij starten
						</label>
						{#if !live}
							<button
								type="button"
								class="btn small"
								aria-label="{adapterName(adapter.index, i)} verwijderen"
								onclick={() => edited!.adapters.splice(i, 1)}>Verwijderen</button
							>
						{/if}
					</div>
				{/each}
				{#if edited.adapters.length < 10 && !live}
					<button type="button" class="btn small add" onclick={addAdapter}>+ Adapter toevoegen</button>
				{/if}
				<p class="hint">
					Een adapter verplaatsen houdt zijn MAC-adres (en dus vaste DHCP-adressen). Een nieuwe adapter
					krijgt een MAC bij de volgende start.
				</p>
			</fieldset>

			<label class="field">
				<span>ISO in het cd-station</span>
				<input
					value={edited.iso_path ?? ''}
					oninput={(e) => (edited!.iso_path = e.currentTarget.value || null)}
					placeholder={edited.cd_available ? 'C:\\ISO\\kali-linux.iso (leeg = geen ISO)' : ''}
					maxlength="260"
					autocomplete="off"
					spellcheck="false"
					class="mono"
					aria-invalid={isoProblem ? 'true' : undefined}
					aria-describedby="iso-hint"
					disabled={working || !edited.cd_available || !!live}
				/>
				{#if !edited.cd_available}
					<span id="iso-hint" class="hint">Deze VM heeft geen cd-station (toe te voegen in VMware).</span>
				{:else if isoProblem}
					<span id="iso-hint" class="field-error">{isoProblem}</span>
				{:else}
					<span id="iso-hint" class="hint">Volledig pad; tip: in Verkenner Shift+rechtsklik → “Als pad kopiëren”.</span>
				{/if}
			</label>

			{#if warnings.length}
				<ul class="warnings">
					{#each warnings as w (w)}<li>{w}</li>{/each}
				</ul>
			{/if}
		{/if}

		{#if error}<p class="field-error" role="alert">{error}</p>{/if}

		<div class="buttons">
			<span class="hint"
				>{live ? 'VMware past de .vmx zelf aan.' : 'Er komt eerst een backup van de .vmx.'}</span
			>
			<button type="button" class="btn" onclick={() => cancel()} disabled={working}>Annuleren</button>
			<button type="submit" class="btn primary" disabled={working || !dirty || !!isoProblem}
				>{working ? 'Opslaan…' : 'Opslaan'}</button
			>
		</div>
	</form>
</dialog>

<style>
	dialog {
		border: 1px solid var(--border);
		border-radius: 12px;
		padding: 0;
		width: min(620px, calc(100vw - 32px));
		box-shadow: 0 20px 50px rgb(0 0 0 / 0.2);
		background: var(--surface);
		color: var(--text);
	}
	dialog::backdrop {
		background: var(--overlay);
	}
	form {
		display: flex;
		flex-direction: column;
		gap: 16px;
		padding: 20px;
	}
	h2 {
		font-size: 17px;
		font-weight: 600;
		margin: 0;
		word-break: break-word;
	}
	.live-note {
		margin: 0;
		font-size: 13px;
		line-height: 1.45;
		color: var(--info-fg);
		background: var(--info-bg);
		border: 1px solid var(--info-border);
		border-radius: var(--radius);
		padding: 8px 10px;
	}
	.row {
		display: grid;
		grid-template-columns: 1fr 1fr;
		gap: 12px;
	}
	.field {
		display: flex;
		flex-direction: column;
		gap: 4px;
		font-size: 13px;
		font-weight: 500;
	}
	.grow {
		flex-grow: 1;
		min-width: 0;
	}
	.grow select {
		width: 100%;
		min-width: 0;
	}
	input:not([type='checkbox']),
	select {
		height: 34px;
		border: 1px solid var(--border-strong);
		border-radius: var(--radius);
		padding: 0 10px;
		font: inherit;
		font-weight: 400;
		background: var(--surface);
		color: var(--text);
		min-width: 0;
	}
	input.mono {
		font-family: 'JetBrains Mono', monospace;
		font-size: 12px;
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
		font-weight: 600;
		margin-bottom: 6px;
	}
	.adapter {
		display: flex;
		align-items: flex-end;
		gap: 10px;
		padding: 10px;
		border: 1px solid var(--border);
		border-radius: var(--radius);
		background: var(--surface-2);
	}
	.check {
		display: flex;
		align-items: center;
		gap: 6px;
		font-size: 12px;
		height: 34px;
		white-space: nowrap;
		color: var(--text-2);
	}
	.btn.small {
		height: 34px;
	}
	.add {
		align-self: flex-start;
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
	.warnings {
		margin: 0;
		padding: 8px 12px 8px 28px;
		border-radius: var(--radius);
		background: var(--warning-bg);
		color: var(--warning-fg);
		font-size: 12px;
	}
	.buttons {
		display: flex;
		align-items: center;
		justify-content: flex-end;
		gap: 8px;
	}
	.buttons .hint {
		margin-right: auto;
	}
</style>
