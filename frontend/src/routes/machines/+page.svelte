<script lang="ts">
	import { api } from '#lib/api.ts';
	import { formatGb, POWER_COLOR, POWER_LABEL, vmResourceUsage, vmSubtitle } from '#lib/format.ts';
	import { vmStore } from '#lib/state.svelte.ts';
	import type { HostInfo } from '#lib/types.ts';
	import { resolve } from '$app/paths';
	import { onMount } from 'svelte';

	let host = $state<HostInfo | null>(null);
	const usage = $derived(vmResourceUsage(vmStore.vms));
	const memory = $derived(host?.memory ?? null);
	const usedPct = $derived(
		memory ? Math.round(((memory.total_mb - memory.available_mb) / memory.total_mb) * 100) : 0
	);

	// Geheugen van de pc verandert continu: elke 10 s opnieuw, zolang dit scherm open is.
	onMount(() => {
		const refresh = () => api.getHost().then((h) => (host = h), () => {});
		refresh();
		const timer = setInterval(refresh, 10_000);
		return () => clearInterval(timer);
	});

	const counts = $derived({
		total: vmStore.vms.length,
		on: vmStore.vms.filter((v) => v.power_state === 'on').length,
		other: vmStore.vms.filter((v) => ['paused', 'suspended'].includes(v.power_state)).length
	});
</script>

<svelte:head><title>Machines · VM Manager</title></svelte:head>

<div class="page">
	<div class="head">
		<div>
			<h1>Machines</h1>
			<p>
				{counts.total} VM's · {counts.on} actief{counts.other
					? ` · ${counts.other} gepauzeerd/gesuspend`
					: ''}
			</p>
		</div>
		<button class="btn" onclick={() => vmStore.refresh()}>Vernieuwen</button>
	</div>

	<section class="stats" aria-label="Gebruik">
		<div class="card stat">
			<div class="stat-label">Actieve VM's krijgen samen</div>
			<div class="stat-value">
				{formatGb(usage.memoryMb)} RAM <span class="muted">· {usage.cpus} vCPU</span>
			</div>
			<div class="stat-sub">
				{usage.count === 0
					? 'Geen VM aan'
					: `${usage.count} ${usage.count === 1 ? 'VM' : "VM's"} aan of gepauzeerd`}
			</div>
		</div>
		{#if memory}
			<div class="card stat">
				<div class="stat-label">Geheugen van deze pc</div>
				<div class="stat-value">
					{formatGb(memory.total_mb - memory.available_mb)}
					<span class="muted">van {formatGb(memory.total_mb)} in gebruik</span>
				</div>
				<div class="bar" aria-hidden="true">
					<div class="bar-fill" class:high={usedPct >= 85} style:width="{usedPct}%"></div>
					{#if memory.total_mb > 0}
						<div
							class="bar-vms"
							title="Toegewezen aan actieve VM's"
							style:width="{Math.min(100, (usage.memoryMb / memory.total_mb) * 100)}%"
						></div>
					{/if}
				</div>
				<div class="stat-sub">
					{usedPct}% in gebruik · {formatGb(memory.available_mb)} vrij · blauw gearceerd: toegewezen
					aan VM's
				</div>
			</div>
		{/if}
	</section>

	{#if vmStore.vms.length}
		<div class="card table-wrap">
			<table>
				<thead>
					<tr><th scope="col">Naam</th><th scope="col">Status</th><th scope="col">Systeem</th></tr>
				</thead>
				<tbody>
					{#each vmStore.vms as vm (vm.id)}
						<tr>
							<td><a href={resolve('/machines/[id]', { id: vm.id })}>{vm.name}</a></td>
							<td>
								<span class="status">
									<span class="dot" style:background={POWER_COLOR[vm.power_state].dot}></span>
									<span style:color={POWER_COLOR[vm.power_state].text}>{POWER_LABEL[vm.power_state]}</span>
								</span>
							</td>
							<td class="muted">{vmSubtitle(vm)}{vm.encrypted ? ' · versleuteld' : ''}</td>
						</tr>
					{/each}
				</tbody>
			</table>
		</div>
	{/if}
</div>

<style>
	.page {
		display: flex;
		flex-direction: column;
		gap: 16px;
		max-width: 1100px;
	}
	.stats {
		display: grid;
		grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
		gap: 12px;
	}
	.stat {
		padding: 14px 16px;
		display: flex;
		flex-direction: column;
		gap: 6px;
	}
	.stat-label {
		font-size: 12px;
		font-weight: 600;
		color: var(--muted);
		text-transform: uppercase;
		letter-spacing: 0.04em;
	}
	.stat-value {
		font-size: 20px;
		font-weight: 700;
	}
	.stat-value .muted {
		font-size: 14px;
		font-weight: 500;
	}
	.stat-sub {
		font-size: 12px;
		color: var(--muted);
	}
	.bar {
		position: relative;
		height: 8px;
		border-radius: 999px;
		background: var(--surface-2);
		overflow: hidden;
	}
	.bar-fill {
		position: absolute;
		inset: 0 auto 0 0;
		background: var(--accent);
		border-radius: 999px;
	}
	.bar-fill.high {
		background: #b45309;
	}
	.bar-vms {
		position: absolute;
		inset: 0 auto 0 0;
		background: repeating-linear-gradient(
			135deg,
			rgb(255 255 255 / 0.55) 0 3px,
			transparent 3px 6px
		);
		border-radius: 999px;
	}
	.head {
		display: flex;
		align-items: flex-end;
		justify-content: space-between;
		gap: 12px;
		flex-wrap: wrap;
	}
	h1 {
		font-size: 22px;
	}
	p {
		margin: 4px 0 0;
		color: var(--muted);
	}
	.table-wrap {
		overflow-x: auto;
	}
	table {
		width: 100%;
		border-collapse: collapse;
	}
	th,
	td {
		text-align: left;
		padding: 10px 16px;
		border-bottom: 1px solid var(--border);
	}
	th {
		font-size: 12px;
		font-weight: 600;
		color: var(--subtle);
		text-transform: uppercase;
		letter-spacing: 0.04em;
	}
	tr:last-child td {
		border-bottom: 0;
	}
	td a {
		font-weight: 600;
		text-decoration: none;
	}
	.status {
		display: inline-flex;
		align-items: center;
		gap: 8px;
		font-weight: 500;
	}
	.muted {
		color: var(--muted);
	}
</style>
