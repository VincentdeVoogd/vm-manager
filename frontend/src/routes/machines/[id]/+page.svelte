<script lang="ts">
	import { api, ApiError } from '#lib/api.ts';
	import {
		ACTION_BUSY,
		actionsFor,
		IP_SOURCE_LABEL,
		NETWORK_STYLE,
		POWER_COLOR,
		POWER_LABEL,
		sameNetworkVms,
		subnetLabel,
		vmSubtitle,
		type ActionButton
	} from '#lib/format.ts';
	import { vmStore } from '#lib/state.svelte.ts';
	import type { Network, VMDetail } from '#lib/types.ts';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';

	let vm = $state<VMDetail | null>(null);
	let networks = $state<Network[]>([]);
	let loadError = $state<string | null>(null);
	let actionError = $state<string | null>(null);
	let busy = $state<string | null>(null);
	let loadSeq = 0;

	const id = $derived(page.params.id ?? '');

	async function load(vmId: string) {
		const seq = ++loadSeq; // oudere antwoorden negeren als je snel van VM wisselt
		try {
			const [detail, nets] = await Promise.all([api.getVm(vmId), api.listNetworks()]);
			if (seq !== loadSeq) return;
			vm = detail;
			networks = nets;
			loadError = null;
		} catch (e) {
			if (seq !== loadSeq) return;
			loadError = e instanceof ApiError ? e.message : String(e);
		}
	}

	$effect(() => {
		const vmId = id;
		vm = null;
		actionError = null;
		load(vmId);
	});

	async function run(button: ActionButton) {
		if (!vm || busy) return;
		if (button.confirm && !window.confirm(button.confirm)) return;
		busy = ACTION_BUSY[button.action];
		actionError = null;
		try {
			const result = await api.power(vm.id, button.action, button.gui ?? false);
			vmStore.update(result);
			await load(vm.id); // ook adapters/IP's kunnen veranderd zijn
		} catch (e) {
			actionError = e instanceof ApiError ? e.message : String(e);
			await load(vm.id);
		} finally {
			busy = null;
		}
	}

	function toolsLabel(v: VMDetail): string {
		if (v.encrypted) return 'onbekend (versleutelde VM)';
		if (v.tools_running == null)
			return v.power_state === 'on' ? 'onbekend' : 'onbekend (VM staat niet aan)';
		return v.tools_running ? 'actief' : 'niet actief';
	}
</script>

<svelte:head><title>{vm?.name ?? 'VM'} · VM Manager</title></svelte:head>

{#if loadError && !vm}
	<div class="alert error" role="alert">{loadError}</div>
{:else if !vm}
	<p class="loading">VM laden…</p>
{:else}
	<div class="page">
		<div class="head">
			<div class="title">
				<h1>{vm.name}</h1>
				<div class="sub">
					<span class="dot" style:background={POWER_COLOR[vm.power_state].dot}></span>
					<span style:color={POWER_COLOR[vm.power_state].text} class="state"
						>{POWER_LABEL[vm.power_state]}</span
					>
					· {vmSubtitle(vm)}
				</div>
			</div>
			<div class="actions" role="group" aria-label="Acties">
				{#each actionsFor(vm.power_state) as b (b.label)}
					<button class="btn {b.variant}" disabled={busy !== null} onclick={() => run(b)}>{b.label}</button>
				{/each}
			</div>
		</div>

		<div class="status" aria-live="polite">
			{#if busy}<div class="alert info">{busy}</div>{/if}
		</div>
		{#if actionError}
			<div class="alert error" role="alert">{actionError}</div>
		{/if}
		{#if vm.encrypted}
			<div class="alert warning">
				<strong>Versleutelde VM.</strong> VMware geeft voor deze VM weinig prijs: netwerkadapters zijn
				niet leesbaar en acties kunnen het VM-wachtwoord vragen. Beheer hem dan in VMware Workstation
				zelf.
			</div>
		{/if}

		<div class="columns">
			<section class="console" aria-label="Console">
				<div class="console-bar">
					<span>Console</span>
					<span class="console-hint">volgt in mijlpaal 4 (VNC, schaalknop, muis vrij)</span>
				</div>
				<div class="screen">
					{#if vm.power_state === 'off'}
						<p>De VM staat uit.</p>
						<button class="btn" disabled={busy !== null} onclick={() => run(actionsFor('off')[1])}
							>Starten in VMware</button
						>
					{:else}
						<p>Hier komt het scherm van de VM.</p>
						<p class="small">Tot dan: open hem in VMware Workstation.</p>
					{/if}
				</div>
				<div class="console-foot">
					<span>VMware Tools: {toolsLabel(vm)}</span>
					<span class="mono path" title={vm.path}>{vm.path}</span>
				</div>
			</section>

			<section class="side card" aria-labelledby="net-title">
				<div class="side-head">
					<h2 id="net-title">Netwerk van deze VM</h2>
					<a href={resolve('/networks')}>Netwerkkaart →</a>
				</div>
				{#if vm.adapters.length === 0}
					<p class="muted">
						{vm.encrypted ? 'Adapters zijn niet leesbaar (versleuteld).' : 'Geen netwerkadapters.'}
					</p>
				{/if}
				{#each vm.adapters as a (a.index)}
					{@const style = NETWORK_STYLE[a.network_type]}
					{@const net = networks.find((n) => n.id === a.network_id)}
					{@const others = sameNetworkVms(networks, a.network_id, vm.id)}
					<div class="adapter" class:disconnected={!a.connected_at_power_on}>
						<div class="adapter-title">
							<span class="swatch" style:background={style.color}></span>
							Adapter {a.index + 1} → {a.network_name}
							{#if !a.connected_at_power_on}<span class="tag">niet verbonden</span>{/if}
						</div>
						<div class="muted small">
							{style.label}{net ? ` · ${subnetLabel(net)}` : ''}{net?.dhcp ? ' · DHCP' : ''}
						</div>
						<div class="ip">
							{#if a.ip.address}
								<span class="mono">{a.ip.address}</span>
								<span class="source">{IP_SOURCE_LABEL[a.ip.source]}</span>
							{:else}
								<span class="mono">—</span>
								<span class="source">IP onbekend</span>
							{/if}
						</div>
						{#if a.ip.detail}<div class="muted small">{a.ip.detail}</div>{/if}
						{#if a.mac}<div class="muted small mono">MAC {a.mac}</div>{/if}
						{#if others.length}
							<div class="muted small">Zelfde netwerk: {others.join(', ')}</div>
						{/if}
					</div>
				{/each}
			</section>
		</div>
	</div>
{/if}

<style>
	.page {
		display: flex;
		flex-direction: column;
		gap: 16px;
	}
	.loading {
		color: var(--muted);
	}
	.head {
		display: flex;
		align-items: center;
		gap: 12px;
		flex-wrap: wrap;
	}
	.title {
		display: flex;
		flex-direction: column;
		gap: 4px;
		margin-right: auto;
	}
	h1 {
		font-size: 22px;
	}
	.sub {
		display: flex;
		align-items: center;
		gap: 6px;
		font-size: 13px;
		color: var(--muted);
		flex-wrap: wrap;
	}
	.state {
		font-weight: 600;
	}
	.actions {
		display: flex;
		gap: 8px;
		flex-wrap: wrap;
	}
	.status:empty {
		display: none;
	}
	.columns {
		display: flex;
		gap: 16px;
		flex-wrap: wrap;
		align-items: flex-start;
	}
	.console {
		flex: 999 1 520px;
		min-width: 0;
		border-radius: var(--radius-lg);
		overflow: hidden;
		border: 1px solid #1f2937;
		background: var(--console-bg);
		display: flex;
		flex-direction: column;
	}
	.console-bar,
	.console-foot {
		padding: 8px 12px;
		background: var(--console-bar);
		color: #d1d5db;
		font-size: 13px;
		display: flex;
		gap: 12px;
		flex-wrap: wrap;
	}
	.console-hint {
		color: #9ca3af;
	}
	.console-foot {
		font-size: 12px;
		color: #9ca3af;
	}
	.path {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		min-width: 0;
		flex: 1;
		text-align: right;
	}
	.screen {
		height: 420px;
		background: #0f2a4a;
		color: #e5e7eb;
		display: flex;
		flex-direction: column;
		align-items: center;
		justify-content: center;
		gap: 8px;
	}
	.screen p {
		margin: 0;
	}
	.screen .small {
		color: #cbd5e1;
	}
	.side {
		flex: 1 1 300px;
		max-width: 380px;
		padding: 16px;
		display: flex;
		flex-direction: column;
		gap: 12px;
	}
	.side-head {
		display: flex;
		align-items: center;
	}
	.side-head h2 {
		font-size: 15px;
		font-weight: 600;
	}
	.side-head a {
		margin-left: auto;
		font-size: 13px;
		font-weight: 500;
	}
	.adapter {
		border: 1px solid var(--border);
		border-radius: 10px;
		padding: 12px;
		display: flex;
		flex-direction: column;
		gap: 6px;
	}
	.adapter.disconnected {
		background: var(--surface-2);
	}
	.adapter-title {
		display: flex;
		align-items: center;
		gap: 8px;
		font-size: 13px;
		font-weight: 600;
		flex-wrap: wrap;
	}
	.swatch {
		width: 10px;
		height: 10px;
		border-radius: 3px;
		flex-shrink: 0;
	}
	.tag {
		font-size: 11px;
		font-weight: 600;
		padding: 1px 6px;
		border-radius: 999px;
		background: #e5e7eb;
		color: var(--text-2);
	}
	.ip {
		display: flex;
		align-items: baseline;
		gap: 8px;
	}
	.ip .mono {
		font-size: 13px;
	}
	.source {
		font-size: 12px;
		color: var(--muted);
	}
	.muted {
		color: var(--muted);
		margin: 0;
	}
	.small {
		font-size: 12px;
	}
</style>
