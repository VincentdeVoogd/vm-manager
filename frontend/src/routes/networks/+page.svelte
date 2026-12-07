<script lang="ts">
	import { onMount } from 'svelte';
	import { api, ApiError } from '#lib/api.ts';
	import {
		internetLabel,
		ipSourceText,
		networkView,
		NETWORK_STYLE,
		POWER_COLOR,
		POWER_LABEL,
		snifferText,
		subnetLabel
	} from '#lib/format.ts';
	import type { HostInfo, Network } from '#lib/types.ts';
	import { resolve } from '$app/paths';

	let networks = $state<Network[]>([]);
	let host = $state<HostInfo | null>(null);
	let error = $state<string | null>(null);
	let loaded = $state(false);
	let showDisconnected = $state(false);
	let onlyActive = $state(readOnlyActive());

	function readOnlyActive(): boolean {
		try {
			// Standaard aan; alleen uit als je het zelf uitzette.
			return localStorage.getItem('vmm.networks.onlyActive') !== 'false';
		} catch {
			return true;
		}
	}
	$effect(() => localStorage.setItem('vmm.networks.onlyActive', String(onlyActive)));

	const rows = $derived(networkView(networks, { onlyActive, showDisconnected }));

	const sniffer = $derived(snifferText(host?.ip_sniffer));
	const physical = $derived(
		host?.adapters.filter((a) => !a.is_virtual && a.is_up && a.ipv4.length > 0) ?? []
	);
	// Met "Alleen actief" ook hier alleen VM's die nu draaien (die zijn nu zichtbaar).
	const bridgedExposed = $derived(
		rows
			.filter((r) => r.network.type === 'bridged')
			.flatMap((r) => r.vms.filter((m) => m.connected).map((m) => m.vm_name))
	);

	async function load() {
		try {
			const [nets, h] = await Promise.all([api.listNetworks(), api.getHost()]);
			networks = nets;
			host = h;
			error = null;
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		} finally {
			loaded = true;
		}
	}

	onMount(load);
</script>

<svelte:head><title>Netwerkkaart · VM Manager</title></svelte:head>

<main>
	<div class="head">
		<div>
			<h1>Netwerkkaart</h1>
			<p>Elke kolom is een netwerk. Je ziet meteen welke VM waar hangt, met welk IP, en wat naar buiten kan.</p>
		</div>
		<label class="toggle">
			<input type="checkbox" bind:checked={onlyActive} />
			Alleen actief
		</label>
		<label class="toggle" class:disabled={onlyActive}>
			<input type="checkbox" bind:checked={showDisconnected} disabled={onlyActive} />
			Toon niet-verbonden adapters
		</label>
		<button class="btn" onclick={load}>Vernieuwen</button>
	</div>

	{#if error}
		<div class="alert error" role="alert">{error}</div>
	{:else if !loaded}
		<p class="muted">Netwerken laden…</p>
	{:else}
		<div class="card hostbar">
			<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="var(--text-2)" stroke-width="2" aria-hidden="true"
				><rect x="2" y="4" width="20" height="13" rx="2"></rect><path d="M8 21h8"></path></svg
			>
			<strong>Jouw pc (host){host ? ` · ${host.hostname}` : ''}</strong>
			<span class="muted">
				{#if physical.length}
					Fysieke adapter{physical.length > 1 ? 's' : ''}:
					{physical.map((a) => `${a.name} · ${a.ipv4.join(', ')}`).join(' — ')}
				{:else}
					Geen actieve fysieke adapter gevonden
				{/if}
			</span>
			<span class="spacer"></span>
			{#if sniffer}<span class="muted small" class:warn={host?.ip_sniffer?.state === 'error'}>{sniffer}</span>{/if}
			<span class="muted small">↓ NAT en Bridged gaan via deze adapter naar buiten</span>
		</div>

		{#if bridgedExposed.length}
			<div class="alert warning" role="note">
				<strong>Let op:</strong>
				{bridgedExposed.join(', ')}
				{bridgedExposed.length === 1 ? 'staat' : 'staan'} op Bridged en
				{bridgedExposed.length === 1 ? 'is' : 'zijn'} daardoor zichtbaar voor iedereen op je thuisnetwerk
				{onlyActive ? "" : "(als de VM draait)"}.
			</div>
		{/if}

		{#if onlyActive && rows.length === 0}
			<p class="muted">Geen VM aan, dus ook geen actief netwerk. Zet "Alleen actief" uit om alle netwerken te zien.</p>
		{/if}

		<div class="grid">
			{#each rows as row (row.network.id)}
				{@const net = row.network}
				{@const style = NETWORK_STYLE[net.type]}
				{@const internet = internetLabel(net)}
				{@const visible = row.vms}
				{@const hidden = row.hidden}
				<section class="card column" aria-labelledby="net-{net.id}">
					<div class="bar" style:background={style.color}></div>
					<div class="body">
						<div class="title">
							<h2 id="net-{net.id}">
								{net.name}{#if net.label}<span class="label">· {net.label}</span>{/if}
							</h2>
							<span class="badge" style:background={style.badgeBg} style:color={style.badgeFg}
								>{style.label}</span
							>
						</div>
						<div class="mono subnet">{subnetLabel(net)}</div>
						<div class="muted small info">
							{style.info}
							{#if net.dhcp}DHCP door VMware.{/if}
							{#if net.gateway}Gateway {net.gateway}.{/if}
						</div>
						<div class="internet" style:color={internet.color}>{internet.text}</div>
						<ul>
							{#each visible as m (`${m.vm_id}-${m.adapter_index}`)}
								<li class:off={!m.connected}>
									<span
										class="dot"
										style:background={POWER_COLOR[m.power_state].dot}
										title={POWER_LABEL[m.power_state]}
									></span>
									<span class="visually-hidden">{POWER_LABEL[m.power_state]}:</span>
									<a href={resolve('/machines/[id]', { id: m.vm_id })}>{m.vm_name}</a>
									<span class="eth">eth{m.adapter_index}</span>
									<span
										class="mono ip"
										title={m.ip.address
											? [ipSourceText(m.ip), m.ip.detail].filter(Boolean).join(' — ')
											: (m.ip.detail ?? '')}
									>
										{m.connected ? (m.ip.address ?? '—') : 'niet verbonden'}
									</span>
								</li>
							{/each}
						</ul>
						{#if visible.length === 0}
							<p class="muted small empty">
								{hidden ? 'Alleen niet-verbonden adapters' : 'Nog geen VM’s op dit netwerk'}
							</p>
						{/if}
						{#if hidden && visible.length}
							<p class="muted small">+ {hidden} {onlyActive ? 'uit of niet verbonden' : 'niet verbonden'}</p>
						{/if}
					</div>
				</section>
			{/each}
		</div>
	{/if}
</main>

<style>
	main {
		max-width: 1360px;
		width: 100%;
		margin: 0 auto;
		padding: 24px 20px;
		display: flex;
		flex-direction: column;
		gap: 20px;
	}
	.head {
		display: flex;
		align-items: flex-end;
		gap: 12px;
		flex-wrap: wrap;
	}
	.head > div {
		margin-right: auto;
	}
	h1 {
		font-size: 24px;
	}
	.head p {
		margin: 4px 0 0;
		color: var(--muted);
	}
	.toggle {
		display: flex;
		align-items: center;
		gap: 8px;
		font-size: 13px;
		color: var(--text-2);
		height: 40px;
	}
	.toggle.disabled {
		opacity: 0.55;
	}
	.hostbar {
		padding: 14px 16px;
		display: flex;
		align-items: center;
		gap: 14px;
		flex-wrap: wrap;
	}
	.spacer {
		flex-grow: 1;
	}
	.grid {
		display: grid;
		grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
		gap: 16px;
		align-items: start;
	}
	.column {
		overflow: hidden;
	}
	.bar {
		height: 4px;
	}
	.body {
		padding: 16px;
		display: flex;
		flex-direction: column;
		gap: 10px;
	}
	.title {
		display: flex;
		align-items: center;
		gap: 8px;
	}
	h2 {
		font-size: 16px;
		font-weight: 700;
	}
	.badge {
		margin-left: auto;
		font-size: 11px;
		font-weight: 600;
		padding: 3px 8px;
		border-radius: 999px;
		white-space: nowrap;
	}
	.subnet {
		font-size: 13px;
	}
	.info {
		line-height: 1.5;
	}
	.internet {
		font-size: 12px;
		font-weight: 600;
	}
	ul {
		list-style: none;
		margin: 0;
		padding: 10px 0 0;
		border-top: 1px solid var(--divider);
		display: flex;
		flex-direction: column;
		gap: 6px;
	}
	li {
		display: flex;
		align-items: center;
		gap: 8px;
		padding: 8px 10px;
		border-radius: var(--radius);
		background: var(--surface-2);
		font-size: 13px;
	}
	li a {
		color: var(--text);
		font-weight: 500;
		text-decoration: none;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	li a:hover {
		color: var(--accent);
		text-decoration: underline;
	}
	li.off a,
	li.off .ip {
		color: var(--subtle);
	}
	.eth {
		font-size: 11px;
		color: var(--subtle);
	}
	.ip {
		margin-left: auto;
		font-size: 12px;
		color: var(--text-2);
		white-space: nowrap;
	}
	.warn {
		color: var(--st-paused);
	}
	.muted {
		color: var(--muted);
		margin: 0;
	}
	.small {
		font-size: 12px;
	}
	.empty {
		padding: 8px 0;
		border-top: 1px solid var(--divider);
	}
	.label {
		margin-left: 0.3em;
		font-weight: 500;
		color: var(--text-2);
	}
</style>
