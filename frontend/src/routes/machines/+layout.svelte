<script lang="ts">
	import { onMount } from 'svelte';
	import { api } from '#lib/api.ts';
	import { formatGb, groupVms, POWER_COLOR, POWER_LABEL, vmResourceUsage } from '#lib/format.ts';
	import { liveStatus } from '#lib/live.svelte.ts';
	import { vmStore } from '#lib/state.svelte.ts';
	import BulkPowerDialog from '#lib/components/BulkPowerDialog.svelte';
	import { parseSplit, VM_DRAG_TYPE } from '#lib/split.ts';
	import { layout } from '#lib/ui.svelte.ts';
	import type { HostInfo } from '#lib/types.ts';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import type { LayoutProps } from './$types';

	let { children }: LayoutProps = $props();
	let host = $state<HostInfo | null>(null);
	let bulkOpen = $state(false);

	const groups = $derived(groupVms(vmStore.vms));
	const currentId = $derived(page.params.id);
	// In de weergave "naast elkaar" zijn alle getoonde VM's "huidig" in de lijst.
	const shown = $derived(
		page.url.pathname.endsWith('/machines/split')
			? parseSplit(page.url.searchParams.get('vms'))
			: currentId
				? [currentId]
				: []
	);

	const LIVE_LABEL = {
		live: 'Live status',
		connecting: 'Live status: verbinden…',
		offline: 'Live status: verbinding weg, opnieuw proberen…'
	} as const;

	// Klein RAM-overzicht linksonder als je met een VM bezig bent (overzicht staat al op /machines).
	const memory = $derived(host?.memory ?? null);
	const vmMemoryMb = $derived(vmResourceUsage(vmStore.vms).memoryMb);
	const pct = (mb: number) => (memory?.total_mb ? Math.min(100, (mb / memory.total_mb) * 100) : 0);

	onMount(() => {
		const refresh = () => api.getHost().then((h) => (host = h), () => (host = null));
		refresh();
		const timer = setInterval(refresh, 10_000);
		return () => clearInterval(timer);
	});
</script>

<div class="layout">
	<aside aria-label="Virtuele machines" class:collapsed={layout.vmListCollapsed}>
		<button
			class="collapse"
			type="button"
			aria-expanded={!layout.vmListCollapsed}
			aria-controls="vm-list"
			aria-label={layout.vmListCollapsed ? 'VM-lijst uitklappen' : 'VM-lijst inklappen'}
			title={layout.vmListCollapsed ? 'VM-lijst uitklappen' : 'VM-lijst inklappen'}
			onclick={() => layout.toggleVmList()}
		>
			<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"
				><rect x="3" y="4" width="18" height="16" rx="2"></rect><path d="M9 4v16"></path><path
					d={layout.vmListCollapsed ? 'm13 10 2 2-2 2' : 'm16 10-2 2 2 2'}
				></path></svg
			>
			<span class="collapse-text">{layout.vmListCollapsed ? 'Uitklappen' : 'Inklappen'}</span>
		</button>
		<div class="list" id="vm-list">
			{#if !vmStore.loaded}
				<p class="hint">VM's laden…</p>
			{:else if vmStore.error}
				<div class="alert error" role="alert">{vmStore.error}</div>
				<button class="btn small" onclick={() => vmStore.refresh()}>Opnieuw proberen</button>
			{:else if groups.length === 0}
				<p class="hint">Geen VM’s gevonden.</p>
			{/if}

			{#each groups as group (group.title)}
				<section>
					<div class="group-head">
						<h2 class="group-title">{group.title} <span>({group.vms.length})</span></h2>
						{#if group.title === 'Actief'}
							<button class="all-off" type="button" onclick={() => (bulkOpen = true)} title="Alle draaiende VM's afsluiten of uitzetten">
								<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" aria-hidden="true"
									><path d="M12 3v9"></path><path d="M6.4 6.4a8 8 0 1 0 11.2 0"></path></svg
								>
								Alles uit
							</button>
						{/if}
					</div>
					<ul>
						{#each group.vms as vm (vm.id)}
							<li>
								<a
									href={resolve('/machines/[id]', { id: vm.id })}
									aria-current={shown.includes(vm.id) ? 'page' : undefined}
									draggable="true"
									ondragstart={(e) => {
										// Op een console slepen = naast elkaar zetten (zie split.ts).
										e.dataTransfer?.setData(VM_DRAG_TYPE, vm.id);
										e.dataTransfer?.setData('text/plain', vm.name);
										if (e.dataTransfer) e.dataTransfer.effectAllowed = 'copyLink';
									}}
									title={layout.vmListCollapsed
										? `${vm.name} (${POWER_LABEL[vm.power_state].toLowerCase()})`
										: undefined}
								>
									<span class="dot" style:background={POWER_COLOR[vm.power_state].dot}></span>
									<span class="name">{vm.name}</span>
									{#if vm.encrypted}
										<svg class="lock" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" role="img" aria-label="versleuteld"
											><rect x="5" y="11" width="14" height="10" rx="2"></rect><path d="M8 11V7a4 4 0 0 1 8 0v4"></path></svg
										>
									{/if}
									{#if vm.is_template}<span class="tpl">template</span>{/if}
									<span class="state" style:color={POWER_COLOR[vm.power_state].text}
										>{POWER_LABEL[vm.power_state]}</span
									>
								</a>
							</li>
						{/each}
					</ul>
				</section>
			{/each}
		</div>

		<div class="host">
			<div class="host-title">Host</div>
			{#if host}
				<div>{host.hostname} · {host.os}</div>
				<div class="vmrest">
					<span class="dot" style:background={host.hypervisor_reachable ? '#16a34a' : '#b91c1c'}></span>
					{host.hypervisor === 'fake'
						? 'Nep-backend (HYPERVISOR=fake)'
						: host.hypervisor_reachable
							? 'vmrest verbonden'
							: 'vmrest niet bereikbaar'}
				</div>
			{:else}
				<div>Geen host-info</div>
			{/if}
			<div class="vmrest" role="status">
				<span
					class="dot"
					class:pulse={liveStatus.state === 'live'}
					style:background={liveStatus.state === 'live'
						? '#16a34a'
						: liveStatus.state === 'connecting'
							? '#d97706'
							: '#b91c1c'}
				></span>
				{LIVE_LABEL[liveStatus.state]}
			</div>
			{#if shown.length && memory}
				<div class="ram" title="Blauw gearceerd: toegewezen aan actieve VM's">
					<div class="ram-text">
						<span>RAM</span>
						<span class="mono"
							>{formatGb(memory.total_mb - memory.available_mb)} / {formatGb(memory.total_mb)}</span
						>
					</div>
					<div
						class="ram-bar"
						role="meter"
						aria-label="Geheugen van deze pc in gebruik"
						aria-valuemin="0"
						aria-valuemax={memory.total_mb}
						aria-valuenow={memory.total_mb - memory.available_mb}
					>
						<span class="used" style:width="{pct(memory.total_mb - memory.available_mb)}%"></span>
						<span class="vms" style:width="{pct(vmMemoryMb)}%"></span>
					</div>
					<div class="ram-sub">VM's: {formatGb(vmMemoryMb)} · vrij {formatGb(memory.available_mb)}</div>
				</div>
			{/if}
		</div>
	</aside>

	<main>
		{@render children()}
	</main>
</div>

{#if bulkOpen}<BulkPowerDialog onClose={() => (bulkOpen = false)} />{/if}

<style>
	.layout {
		display: flex;
		flex-grow: 1;
		min-height: 0;
	}
	aside {
		width: 272px;
		flex-shrink: 0;
		background: var(--surface);
		border-right: 1px solid var(--border);
		padding: 16px 12px;
		display: flex;
		flex-direction: column;
		gap: 18px;
		position: sticky;
		top: 56px;
		height: calc(100vh - 56px);
	}
	aside {
		transition: width 0.15s ease;
	}
	.collapse {
		display: flex;
		align-items: center;
		gap: 8px;
		align-self: flex-end;
		background: none;
		border: 1px solid transparent;
		border-radius: var(--radius);
		padding: 4px 6px;
		margin: -6px 0 -10px;
		font: inherit;
		font-size: 12px;
		color: var(--muted);
		cursor: pointer;
	}
	.collapse:hover {
		background: var(--surface-2);
		color: var(--text);
	}
	.collapse:focus-visible {
		outline: 2px solid var(--accent);
	}
	/* Ingeklapt: smalle strook met alleen de statusbolletjes. De namen blijven in de
	   toegankelijkheidsboom (sr-only) en als tooltip. */
	aside.collapsed {
		width: 60px;
		padding: 12px 8px;
	}
	aside.collapsed .collapse {
		align-self: center;
	}
	aside.collapsed .collapse-text,
	aside.collapsed .group-title,
	aside.collapsed .state,
	aside.collapsed .tpl,
	aside.collapsed .lock,
	aside.collapsed .host,
	aside.collapsed .ram,
	aside.collapsed .hint {
		display: none;
	}
	aside.collapsed .name {
		position: absolute;
		width: 1px;
		height: 1px;
		overflow: hidden;
		clip: rect(0 0 0 0);
	}
	aside.collapsed li a {
		justify-content: center;
		padding: 10px 0;
	}
	aside.collapsed section + section {
		border-top: 1px solid var(--border);
		padding-top: 10px;
	}
	@media (prefers-reduced-motion: reduce) {
		aside {
			transition: none;
		}
	}
	.list {
		display: flex;
		flex-direction: column;
		gap: 18px;
		overflow-y: auto;
		flex-grow: 1;
	}
	.group-head {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: 8px;
		padding-bottom: 6px;
	}
	.group-head .group-title {
		padding-bottom: 0;
	}
	.all-off {
		display: inline-flex;
		align-items: center;
		gap: 4px;
		font: inherit;
		font-size: 11px;
		font-weight: 600;
		color: var(--danger);
		background: none;
		border: 1px solid var(--danger-border);
		border-radius: 999px;
		padding: 2px 8px;
		cursor: pointer;
	}
	.all-off:hover {
		background: var(--error-bg);
	}
	.all-off:focus-visible {
		outline: 2px solid var(--accent);
	}
	aside.collapsed .all-off {
		display: none;
	}
	.group-title {
		font-size: 11px;
		font-weight: 600;
		letter-spacing: 0.06em;
		text-transform: uppercase;
		color: var(--subtle);
		padding: 0 8px 6px;
	}
	.group-title span {
		font-weight: 500;
	}
	ul {
		list-style: none;
		margin: 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 2px;
	}
	li a {
		display: flex;
		align-items: center;
		gap: 10px;
		padding: 9px 8px;
		border-radius: var(--radius);
		color: var(--text);
		text-decoration: none;
	}
	li a:hover {
		background: var(--surface-2);
	}
	li a[aria-current='page'] {
		background: var(--accent-soft);
		font-weight: 600;
	}
	.name {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}
	.lock {
		color: var(--muted);
		flex-shrink: 0;
	}
	.state {
		margin-left: auto;
		font-size: 12px;
		font-weight: 500;
		flex-shrink: 0;
	}
	.hint {
		color: var(--muted);
		padding: 0 8px;
		margin: 0;
	}
	.ram {
		margin-top: 4px;
		padding-top: 8px;
		border-top: 1px solid var(--divider);
		font-size: 11px;
		color: var(--muted);
		display: flex;
		flex-direction: column;
		gap: 4px;
	}
	.ram-text {
		display: flex;
		justify-content: space-between;
		font-weight: 600;
		color: var(--text-2);
	}
	.ram-bar {
		position: relative;
		height: 6px;
		border-radius: 999px;
		background: var(--surface-2);
		border: 1px solid var(--border);
		overflow: hidden;
	}
	.ram-bar span {
		position: absolute;
		inset: 0 auto 0 0;
	}
	.ram-bar .used {
		background: var(--muted);
		opacity: 0.45;
	}
	.ram-bar .vms {
		background: repeating-linear-gradient(
			-45deg,
			var(--accent) 0 3px,
			color-mix(in srgb, var(--accent) 55%, transparent) 3px 6px
		);
	}
	.host {
		padding: 12px;
		border-radius: 10px;
		background: var(--surface-2);
		border: 1px solid var(--border);
		font-size: 12px;
		color: var(--muted);
		display: flex;
		flex-direction: column;
		gap: 6px;
	}
	.host-title {
		font-weight: 600;
		color: var(--text);
	}
	.vmrest {
		display: flex;
		align-items: center;
		gap: 6px;
	}
	main {
		flex-grow: 1;
		min-width: 0;
		padding: 20px;
	}
	@media (max-width: 760px) {
		.layout {
			flex-direction: column;
		}
		aside {
			width: auto;
			height: auto;
			position: static;
			border-right: 0;
			border-bottom: 1px solid var(--border);
		}
	}
	.tpl {
		font-size: 10px;
		font-weight: 600;
		color: var(--tag-fg);
		background: var(--tag-bg);
		border-radius: 999px;
		padding: 0 6px;
		flex-shrink: 0;
	}
	.pulse {
		animation: pulse 2s ease-in-out infinite;
	}
	@keyframes pulse {
		50% {
			opacity: 0.4;
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.pulse {
			animation: none;
		}
	}
</style>
