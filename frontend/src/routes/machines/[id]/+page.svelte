<script lang="ts">
	import { api, ApiError } from '#lib/api.ts';
	import CloneDialog from '#lib/components/CloneDialog.svelte';
	import SettingsDialog from '#lib/components/SettingsDialog.svelte';
	import Console from '#lib/components/Console.svelte';
	import DeleteDialog from '#lib/components/DeleteDialog.svelte';
	import Snapshots from '#lib/components/Snapshots.svelte';
	import {
		ACTION_BUSY,
		actionsFor,
		ipSourceText,
		NETWORK_STYLE,
		POWER_COLOR,
		POWER_LABEL,
		sameNetworkVms,
		subnetLabel,
		vmSubtitle,
		type ActionButton
	} from '#lib/format.ts';
	import { vmStore } from '#lib/state.svelte.ts';
	import { isVmDrag, VM_DRAG_TYPE } from '#lib/split.ts';
	import { layout } from '#lib/ui.svelte.ts';
	import type { Network, VMDetail } from '#lib/types.ts';
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';

	let vm = $state<VMDetail | null>(null);
	let networks = $state<Network[]>([]);
	let loadError = $state<string | null>(null);
	let actionError = $state<string | null>(null);
	let busy = $state<string | null>(null);
	let cloning = $state(false);
	let editing = $state(false);
	let deleting = $state(false);
	let moreOpen = $state(false);

	// Menu "Meer" sluiten bij een klik ernaast of Escape (capture: de console vangt klikken af).
	function onWindowPointerDown(e: PointerEvent) {
		if (moreOpen && !(e.target as Element).closest('.more')) moreOpen = false;
	}
	function onWindowKeydown(e: KeyboardEvent) {
		if (e.key === 'Escape') moreOpen = false;
	}
	// Alleen verbonden adapters; de rest achter een knop (geldt per bezoek).
	let showAllAdapters = $state(false);
	const hiddenAdapters = $derived(vm?.adapters.filter((a) => !a.connected_at_power_on).length ?? 0);
	let loadSeq = 0;

	const id = $derived(page.params.id ?? '');

	async function load(vmId: string) {
		const seq = ++loadSeq; // oudere antwoorden negeren als je snel van VM wisselt
		// De VM (en dus de console) meteen tonen; de netwerken (voor "zelfde netwerk") vullen
		// het zijpaneel aan zodra ze er zijn. Niet op elkaar wachten.
		const nets = api.listNetworks().then(
			(list) => {
				if (seq === loadSeq) networks = list;
			},
			() => {} // zijpaneel toont dan alleen de adapters
		);
		try {
			const detail = await api.getVm(vmId);
			if (seq !== loadSeq) return;
			vm = detail;
			vmStore.update(detail); // bv. na terugzetten naar een snapshot
			loadError = null;
		} catch (e) {
			if (seq !== loadSeq) return;
			loadError = e instanceof ApiError ? e.message : String(e);
		}
		await nets;
	}

	$effect(() => {
		const vmId = id;
		vm = null;
		actionError = null;
		load(vmId);
	});

	// Live status: verandert deze VM buiten deze pagina (bv. in Workstation of via Ctrl+K),
	// dan de details opnieuw laden: ook adapters, IP's en Tools kunnen dan veranderd zijn.
	$effect(() => {
		const live = vmStore.vms.find((v) => v.id === id);
		if (!vm || !live || busy) return;
		if (live.power_state !== vm.power_state || live.is_template !== vm.is_template) load(vm.id);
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

	async function cloneCreated(clone: VMDetail) {
		await vmStore.refresh(); // nieuwe VM in de zijbalk
		await goto(resolve('/machines/[id]', { id: clone.id }));
	}

	async function vmDeleted() {
		await vmStore.refresh();
		await goto(resolve('/machines'));
	}

	async function toggleTemplate() {
		if (!vm || busy) return;
		const on = !vm.is_template;
		const msg = on
			? `"${vm.name}" als template markeren?\n\n` +
				'In template-modus beschermt VMware Workstation de VM en zijn snapshots tegen ' +
				'verwijderen, zodat gekoppelde klonen blijven werken. ' +
				'De .vmx wordt aangepast (met backup).'
			: `Template-modus van "${vm.name}" uitzetten? De .vmx wordt aangepast (met backup).`;
		if (!window.confirm(msg)) return;
		busy = on ? 'Template-modus aanzetten…' : 'Template-modus uitzetten…';
		actionError = null;
		try {
			const detail = await api.setTemplate(vm.id, on);
			vm = detail;
			vmStore.update(detail);
		} catch (e) {
			actionError = e instanceof ApiError ? e.message : String(e);
		} finally {
			busy = null;
		}
	}

	// ---- een VM uit de zijbalk op dit scherm slepen = naast elkaar zetten ----
	let dropping = $state(false);
	function onDragOver(e: DragEvent) {
		if (!isVmDrag(e)) return;
		e.preventDefault();
		if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy';
		dropping = true;
	}
	function onDragLeave(e: DragEvent) {
		const to = e.relatedTarget as Node | null;
		if (!to || !(e.currentTarget as Node).contains(to)) dropping = false;
	}
	function onDrop(e: DragEvent) {
		dropping = false;
		const other = e.dataTransfer?.getData(VM_DRAG_TYPE);
		if (!vm || !other || other === vm.id) return;
		e.preventDefault();
		void goto(`${resolve('/machines/split')}?vms=${vm.id},${other}`);
	}

	function toolsLabel(v: VMDetail): string {
		if (v.encrypted) return 'onbekend (versleutelde VM)';
		if (v.tools_running == null)
			return v.power_state === 'on' ? 'onbekend' : 'onbekend (VM staat niet aan)';
		return v.tools_running ? 'actief' : 'niet actief';
	}
</script>

<svelte:head><title>{vm?.name ?? 'VM'} · VM Manager</title></svelte:head>

<svelte:window onpointerdowncapture={onWindowPointerDown} onkeydown={onWindowKeydown} />

{#if loadError && !vm}
	<div class="alert error" role="alert">{loadError}</div>
{:else if !vm}
	<p class="loading">VM laden…</p>
{:else}
	<div class="page">
		<div class="head">
			<div class="title">
				<h1>
					{vm.name}
					{#if vm.is_template}<span class="badge">Template</span>{/if}
				</h1>
				<div class="sub">
					<span class="dot" style:background={POWER_COLOR[vm.power_state].dot}></span>
					<span style:color={POWER_COLOR[vm.power_state].text} class="state"
						>{POWER_LABEL[vm.power_state]}</span
					>
					· {vmSubtitle(vm)}
				</div>
				{#if vm.linked_clone_of}
					<div class="sub">Gekoppelde kloon van <strong>{vm.linked_clone_of}</strong></div>
				{/if}
			</div>
			<div class="actions" role="group" aria-label="Acties">
				{#each actionsFor(vm.power_state) as b (b.label)}
					<button class="btn small {b.variant}" disabled={busy !== null} onclick={() => run(b)}
						>{b.label}</button
					>
				{/each}
				<span class="sep" aria-hidden="true"></span>
				<button
					class="btn small"
					disabled={busy !== null || vm.encrypted || !['off', 'on'].includes(vm.power_state)}
					title={vm.encrypted
						? 'Versleutelde VM: wijzig hem in VMware Workstation'
						: vm.power_state === 'on'
							? 'De VM draait: alleen het netwerk van een adapter wisselen'
							: vm.power_state !== 'off'
								? 'Alleen als de VM uit staat of draait'
								: 'vCPU, geheugen, netwerkadapters en ISO'}
					onclick={() => (editing = true)}>Instellingen…</button
				>
				<div class="more">
					<button
						class="btn small"
						aria-haspopup="menu"
						aria-expanded={moreOpen}
						disabled={busy !== null}
						onclick={() => (moreOpen = !moreOpen)}>Meer ▾</button
					>
					{#if moreOpen}
						<div class="more-menu" role="menu">
							<button
								role="menuitem"
								disabled={vm.encrypted}
								title={vm.encrypted ? 'Versleutelde VM: kloon hem in VMware Workstation' : undefined}
								onclick={() => {
									moreOpen = false;
									cloning = true;
								}}>Klonen…</button
							>
							<button
								role="menuitemcheckbox"
								aria-checked={vm.is_template}
								disabled={vm.encrypted || vm.power_state !== 'off'}
								title={vm.power_state !== 'off' ? 'Alleen als de VM uit staat' : undefined}
								onclick={() => {
									moreOpen = false;
									toggleTemplate();
								}}>{vm.is_template ? 'Geen template meer' : 'Maak template'}</button
							>
							<button
								role="menuitem"
								class="danger"
								onclick={() => {
									moreOpen = false;
									deleting = true;
								}}>Verwijderen…</button
							>
						</div>
					{/if}
				</div>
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

		{#if editing}
			<SettingsDialog
				{vm}
				onSaved={(saved) => {
					vm = saved;
					vmStore.refresh(); // vCPU/RAM in de lijst en het RAM-overzicht
					load(saved.id); // ook netwerken/IP's opnieuw
				}}
				onClose={() => (editing = false)}
			/>
		{/if}

		{#if cloning}
			<CloneDialog
				{vm}
				existingNames={vmStore.vms.map((v) => v.name)}
				onCreated={cloneCreated}
				onClose={() => (cloning = false)}
			/>
		{/if}

		{#if deleting}
			<DeleteDialog {vm} onDeleted={vmDeleted} onClose={() => (deleting = false)} />
		{/if}

		<div
			class="columns"
			role="region"
			aria-label="Console en details"
			ondragover={onDragOver}
			ondragleave={onDragLeave}
			ondrop={onDrop}
		>
			{#if dropping}
				<div class="drop" aria-hidden="true"><span>Loslaten om naast {vm.name} te zetten</span></div>
			{/if}
			<Console vm={vm} busy={busy !== null} onAction={run} onChanged={() => load(vm!.id)}>
				{#snippet foot()}
					<span>VMware Tools: {toolsLabel(vm!)}</span>
					<span class="mono path" title={vm!.path}>{vm!.path}</span>
				{/snippet}
			</Console>

			{#if layout.detailsCollapsed}
				<button
					class="side-strip"
					type="button"
					aria-expanded="false"
					aria-controls="side-col"
					aria-label="Netwerk en snapshots uitklappen"
					onclick={() => layout.toggleDetails()}
				>
					<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"
						><path d="m15 6-6 6 6 6"></path></svg
					>
					<span>Netwerk &amp; snapshots</span>
				</button>
			{:else}
			<div class="side-col" id="side-col">
				<button
					class="side-collapse"
					type="button"
					aria-expanded="true"
					aria-controls="side-col"
					aria-label="Netwerk en snapshots inklappen"
					onclick={() => layout.toggleDetails()}
				>
					Inklappen
					<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"
						><path d="m9 6 6 6-6 6"></path></svg
					>
				</button>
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
					{#each vm.adapters.filter((a) => showAllAdapters || a.connected_at_power_on) as a (a.index)}
						{@const style = NETWORK_STYLE[a.network_type]}
						{@const net = networks.find((n) => n.id === a.network_id)}
						{@const others = sameNetworkVms(networks, a.network_id, vm.id)}
						<div class="adapter" class:disconnected={!a.connected_at_power_on}>
							<div class="adapter-title">
								<span class="swatch" style:background={style.color}></span>
								Adapter {a.index + 1} → {a.network_name}{#if net?.label ?? a.label}<span
										class="net-label">· {net?.label ?? a.label}</span
									>{/if}
								{#if !a.connected_at_power_on}<span class="tag">niet verbonden</span>{/if}
							</div>
							<div class="muted small">
								{style.label}{net ? ` · ${subnetLabel(net)}` : ''}{net?.dhcp ? ' · DHCP' : ''}
							</div>
							<div class="ip">
								{#if a.ip.address}
									<span class="mono">{a.ip.address}</span>
									<span class="source">{ipSourceText(a.ip)}</span>
								{:else}
									<span class="mono">—</span>
									<span class="source">IP onbekend</span>
								{/if}
							</div>
							{#if a.ip.detail}<div class="muted small">{a.ip.detail}</div>{/if}
							{#if a.mac}<div class="muted small mono">MAC {a.mac}</div>{/if}
							{#if others.length}
								<div class="peers">
									<div class="peers-title">Ook actief op dit netwerk</div>
									<ul>
										{#each others as o (o.vm_id)}
											<li>
												<a href={resolve('/machines/[id]', { id: o.vm_id })}>{o.vm_name}</a>
												<span
													class="mono peer-ip"
													title={o.ip.address ? ipSourceText(o.ip) : (o.ip.detail ?? 'IP onbekend')}
													>{o.ip.address ?? 'IP onbekend'}</span
												>
											</li>
										{/each}
									</ul>
								</div>
							{/if}
						</div>
					{/each}
					{#if hiddenAdapters > 0}
						<button
							class="link-btn"
							type="button"
							aria-expanded={showAllAdapters}
							onclick={() => (showAllAdapters = !showAllAdapters)}
						>
							{showAllAdapters
								? 'Niet-verbonden adapters verbergen'
								: `+ ${hiddenAdapters} niet-verbonden adapter${hiddenAdapters === 1 ? '' : 's'} tonen`}
						</button>
					{/if}
				</section>
				<Snapshots vm={vm} busy={busy !== null} onChanged={() => load(vm!.id)} />
			</div>
			{/if}
		</div>
	</div>
{/if}

<style>
	.peers {
		margin-top: 4px;
		border-top: 1px solid var(--border);
		padding-top: 6px;
	}
	.peers-title {
		font-size: 12px;
		color: var(--muted);
		margin-bottom: 2px;
	}
	.peers ul {
		list-style: none;
		margin: 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 2px;
	}
	.peers li {
		display: flex;
		justify-content: space-between;
		gap: 8px;
		font-size: 13px;
	}
	.peer-ip {
		color: var(--text-2);
		font-size: 12px;
	}
	.page {
		display: flex;
		flex-direction: column;
		gap: 12px;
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
		gap: 2px;
		margin-right: auto;
	}
	h1 {
		font-size: 20px;
		display: flex;
		align-items: center;
		gap: 8px;
		flex-wrap: wrap;
	}
	.badge {
		font-size: 11px;
		font-weight: 600;
		letter-spacing: 0.02em;
		color: var(--tag-fg);
		background: var(--tag-bg);
		border-radius: 999px;
		padding: 2px 8px;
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
		align-items: center;
		gap: 6px;
		flex-wrap: wrap;
	}
	.sep {
		width: 1px;
		height: 20px;
		margin: 0 4px;
		background: var(--border);
	}
	.more {
		position: relative;
	}
	.more-menu {
		position: absolute;
		right: 0;
		top: calc(100% + 4px);
		z-index: 20;
		min-width: 190px;
		display: flex;
		flex-direction: column;
		padding: 4px;
		background: var(--surface);
		color: var(--text);
		border: 1px solid var(--border);
		border-radius: var(--radius);
		box-shadow: 0 10px 30px rgb(0 0 0 / 0.25);
	}
	.more-menu button {
		background: none;
		border: 0;
		border-radius: 6px;
		padding: 7px 10px;
		font: inherit;
		font-size: 13px;
		text-align: left;
		color: var(--text);
		cursor: pointer;
	}
	.more-menu button:hover:not(:disabled) {
		background: var(--accent-soft);
	}
	.more-menu button:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: -2px;
	}
	.more-menu button:disabled {
		opacity: 0.5;
		cursor: not-allowed;
	}
	.more-menu .danger {
		color: var(--danger);
	}
	.status:empty {
		display: none;
	}
	.drop {
		position: absolute;
		inset: 0;
		z-index: 5;
		display: grid;
		place-items: center;
		border: 2px dashed var(--accent);
		border-radius: var(--radius-lg);
		background: color-mix(in srgb, var(--accent-soft) 70%, transparent);
		pointer-events: none;
	}
	.drop span {
		font-weight: 600;
		color: var(--accent);
		background: var(--surface);
		padding: 8px 16px;
		border-radius: 999px;
		box-shadow: 0 4px 16px rgb(0 0 0 / 0.12);
	}
	.columns {
		position: relative;
		display: flex;
		gap: 16px;
		flex-wrap: wrap;
		align-items: flex-start;
	}
	.path {
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
		min-width: 0;
		margin-left: 12px;
	}
	.side-col {
		flex: 1 1 300px;
		max-width: 380px;
		display: flex;
		flex-direction: column;
		gap: 16px;
		min-width: 0;
	}
	.side {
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
		background: var(--border);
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
	.link-btn {
		align-self: flex-start;
		padding: 0;
		border: 0;
		background: none;
		color: var(--accent);
		font: inherit;
		font-size: 12px;
		cursor: pointer;
	}
	.link-btn:hover {
		text-decoration: underline;
	}
	.muted {
		color: var(--muted);
		margin: 0;
	}
	.small {
		font-size: 12px;
	}
	.net-label {
		font-weight: 500;
		color: var(--text-2);
	}
	.side-collapse {
		align-self: flex-end;
		display: flex;
		align-items: center;
		gap: 4px;
		margin: -8px 0 -10px;
		padding: 4px 6px;
		background: none;
		border: 0;
		border-radius: var(--radius);
		font: inherit;
		font-size: 12px;
		color: var(--muted);
		cursor: pointer;
	}
	.side-collapse:hover,
	.side-strip:hover {
		background: var(--surface-2);
		color: var(--text);
	}
	.side-strip {
		flex: 0 0 36px;
		align-self: stretch;
		display: flex;
		flex-direction: column;
		align-items: center;
		gap: 10px;
		padding: 12px 0;
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: 12px;
		font: inherit;
		font-size: 12px;
		font-weight: 500;
		color: var(--muted);
		cursor: pointer;
	}
	.side-strip span {
		writing-mode: vertical-rl;
	}
	.side-collapse:focus-visible,
	.side-strip:focus-visible {
		outline: 2px solid var(--accent);
	}
</style>
