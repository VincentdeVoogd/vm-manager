<script lang="ts">
	import { onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { api, ApiError } from '#lib/api.ts';
	import { guestOsLabel, NETWORK_STYLE, POWER_COLOR, POWER_LABEL, subnetLabel } from '#lib/format.ts';
	import { vmStore } from '#lib/state.svelte.ts';
	import { layoutTopology, SIZES } from '#lib/topology.ts';
	import type { HostInfo, Network, NetworkType, TopologyLink } from '#lib/types.ts';

	let networks = $state<Network[]>([]);
	let links = $state<TopologyLink[]>([]);
	let host = $state<HostInfo | null>(null);
	let error = $state<string | null>(null);
	let loaded = $state(false);
	let onlyActive = $state(readBool('vmm.topology.onlyActive', true));
	let zoom = $state(1);

	// Tekenen: eerst VM A, dan VM B, dan een naam.
	let drawing = $state(false);
	let first = $state<string | null>(null);
	let pending = $state<{ a: string; b: string } | null>(null);
	let linkLabel = $state('Tailscale');
	let linkError = $state<string | null>(null);
	let saving = $state(false);
	let hoverLink = $state<string | null>(null);

	function readBool(key: string, fallback: boolean): boolean {
		try {
			const v = localStorage.getItem(key);
			return v === null ? fallback : v === 'true';
		} catch {
			return fallback;
		}
	}
	$effect(() => localStorage.setItem('vmm.topology.onlyActive', String(onlyActive)));

	const layout = $derived(layoutTopology(networks, { onlyActive, links }));
	const os = $derived(new Map(vmStore.vms.map((v) => [v.id, guestOsLabel(v.guest_os)])));
	const nameOf = (id: string) =>
		vmStore.vms.find((v) => v.id === id)?.name ??
		networks.flatMap((n) => n.vms).find((m) => m.vm_id === id)?.vm_name ??
		'onbekende VM';
	const usedTypes = $derived(
		(['bridged', 'nat', 'hostonly', 'custom', 'lansegment'] as NetworkType[]).filter((t) =>
			layout.buses.some((b) => b.network.type === t)
		)
	);

	async function load() {
		try {
			const [nets, l, h] = await Promise.all([
				api.listNetworks(),
				api.listTopologyLinks(),
				api.getHost().catch(() => null)
			]);
			networks = nets;
			links = l;
			host = h;
			error = null;
		} catch (e) {
			error = e instanceof ApiError ? e.message : String(e);
		} finally {
			loaded = true;
		}
	}

	onMount(() => {
		if (!vmStore.loaded) void vmStore.refresh();
		void load();
	});

	// Gaat een VM aan of uit (live status), dan de tekening bijwerken.
	const powerKey = $derived(vmStore.vms.map((v) => `${v.id}:${v.power_state}`).join(','));
	let lastKey = '';
	$effect(() => {
		const key = powerKey;
		if (lastKey && key !== lastKey) void load();
		lastKey = key;
	});

	// ---- tekenen ----
	function toggleDrawing() {
		drawing = !drawing;
		first = null;
		pending = null;
		linkError = null;
	}
	function onVm(id: string) {
		if (!drawing) {
			void goto(resolve('/machines/[id]', { id }));
			return;
		}
		if (pending) return;
		if (!first) first = id;
		else if (first === id) first = null;
		else {
			pending = { a: first, b: id };
			linkLabel = 'Tailscale';
			linkError = null;
		}
	}
	async function saveLink(e: SubmitEvent) {
		e.preventDefault();
		if (!pending) return;
		saving = true;
		try {
			const made = await api.addTopologyLink({ ...pending, label: linkLabel.trim() });
			links = [...links, made];
			drawing = false;
			first = null;
			pending = null;
		} catch (err) {
			linkError = err instanceof ApiError ? err.message : String(err);
		} finally {
			saving = false;
		}
	}
	async function removeLink(id: string) {
		try {
			await api.deleteTopologyLink(id);
			links = links.filter((l) => l.id !== id);
		} catch (err) {
			error = err instanceof ApiError ? err.message : String(err);
		}
	}
	function onKey(e: KeyboardEvent) {
		if (e.key === 'Escape' && drawing) toggleDrawing();
	}

	const ZOOMS = [0.5, 0.67, 0.8, 1, 1.25, 1.5];
	function zoomBy(step: number) {
		const i = ZOOMS.findIndex((z) => z >= zoom - 0.001);
		zoom = ZOOMS[Math.min(ZOOMS.length - 1, Math.max(0, (i < 0 ? 3 : i) + step))];
	}
	let canvas = $state<HTMLDivElement>();
	function fit() {
		if (!canvas) return;
		zoom = Math.max(0.4, Math.min(1.5, (canvas.clientWidth - 2) / layout.width));
	}

	// Eerste keer: past de tekening niet, dan passend maken (niet kleiner dan 60%).
	let autoFitted = false;
	$effect(() => {
		if (autoFitted || !canvas || layout.vms.length === 0) return;
		autoFitted = true;
		const scale = (canvas.clientWidth - 2) / layout.width;
		if (scale < 1) zoom = Math.max(0.6, scale);
	});

	const hostLabel = (t: NetworkType) => (t === 'hostonly' ? 'alleen je pc' : 'internet');
</script>

<svelte:head><title>Topologie · VM Manager</title></svelte:head>
<svelte:window onkeydown={onKey} />

<main>
	<div class="head">
		<div>
			<h1>Topologie</h1>
			<p>
				Hoe je VM's met elkaar en met je pc verbonden zijn. Een VM met meerdere netwerken (bv. een
				firewall) staat boven de netwerken erachter.
			</p>
		</div>
		<label class="toggle">
			<input type="checkbox" bind:checked={onlyActive} />
			Alleen actief
		</label>
		<button class="btn" class:primary={drawing} aria-pressed={drawing} onclick={toggleDrawing}>
			{drawing ? 'Stoppen met tekenen' : '+ Verbinding tekenen'}
		</button>
		<button class="btn" onclick={load}>Vernieuwen</button>
	</div>

	{#if error}
		<div class="alert error" role="alert">{error}</div>
	{/if}

	{#if !loaded}
		<p class="muted">Topologie laden…</p>
	{:else if layout.vms.length === 0}
		<div class="card empty">
			<p>
				{onlyActive
					? 'Er draait geen VM met een verbonden netwerkadapter.'
					: 'Geen VM met een verbonden netwerkadapter.'}
			</p>
			{#if onlyActive}
				<button class="btn" onclick={() => (onlyActive = false)}>Toon ook VM's die uit staan</button>
			{/if}
		</div>
	{:else}
		<section class="card board" aria-label="Topologie-tekening">
			<div class="toolbar">
				{#if drawing}
					<span class="draw-hint" role="status">
						{#if pending}
							Naam van de verbinding tussen <strong>{nameOf(pending.a)}</strong> en
							<strong>{nameOf(pending.b)}</strong>:
						{:else if first}
							Klik nu op de tweede VM (verbonden met <strong>{nameOf(first)}</strong>). Esc om te stoppen.
						{:else}
							Klik op de eerste VM van de verbinding, bv. een kant van een Tailscale- of VPN-tunnel.
						{/if}
					</span>
					{#if pending}
						<form class="link-form" onsubmit={saveLink}>
							<label class="visually-hidden" for="link-label">Naam van de verbinding</label>
							<!-- svelte-ignore a11y_autofocus -->
							<input id="link-label" bind:value={linkLabel} maxlength="40" required autofocus />
							<button class="btn primary small" disabled={saving || !linkLabel.trim()}>Opslaan</button>
							<button type="button" class="btn small" onclick={toggleDrawing}>Annuleren</button>
						</form>
					{/if}
					{#if linkError}<span class="link-error" role="alert">{linkError}</span>{/if}
				{:else}
					<ul class="legend" aria-label="Legenda">
						{#each usedTypes as t (t)}
							<li><span class="swatch" style:background={NETWORK_STYLE[t].color}></span>{NETWORK_STYLE[t].label}</li>
						{/each}
						{#if layout.links.length}
							<li><span class="swatch dashed"></span>Zelf getekend</li>
						{/if}
					</ul>
				{/if}
				<span class="spacer"></span>
				<div class="zoom" role="group" aria-label="Zoom">
					<button class="btn small" onclick={() => zoomBy(-1)} aria-label="Uitzoomen" disabled={zoom <= ZOOMS[0]}>−</button>
					<button class="btn small pct" onclick={() => (zoom = 1)} title="Terug naar 100%">{Math.round(zoom * 100)}%</button>
					<button class="btn small" onclick={() => zoomBy(1)} aria-label="Inzoomen" disabled={zoom >= ZOOMS[ZOOMS.length - 1]}>+</button>
					<button class="btn small" onclick={fit}>Passend</button>
				</div>
			</div>

			<div class="canvas" class:drawing bind:this={canvas}>
				<svg
					width={layout.width * zoom}
					height={layout.height * zoom}
					viewBox="0 0 {layout.width} {layout.height}"
					role="img"
					aria-label="Netwerken en VM's"
				>
					<!-- Lijnen van je pc naar de netwerken met een uitgang -->
					{#each layout.hostWires as w, i (i)}
						<path class="wire" d={w.d} stroke={NETWORK_STYLE[w.type].color} />
						<text class="wire-label" x={w.labelX} y={w.labelY}>{hostLabel(w.type)}</text>
					{/each}

					<!-- Lijnen van VM's naar netwerken -->
					{#each layout.wires as w, i (i)}
						<path class="wire" class:extra={w.extra} d={w.d} stroke={NETWORK_STYLE[w.type].color} />
					{/each}

					<!-- Netwerken als dikke bus -->
					{#each layout.buses as b (b.network.id)}
						{@const s = NETWORK_STYLE[b.network.type]}
						<line class="bus" x1={b.x1} x2={b.x2} y1={b.y} y2={b.y} stroke={s.color} />
						<foreignObject x={b.x1} y={b.y - 38} width={Math.max(b.x2 - b.x1, SIZES.busLabelW)} height="30">
							<div class="bus-label">
								<span class="badge" style:background={s.badgeBg} style:color={s.badgeFg}>{s.label}</span>
								<strong>{b.network.name}</strong>
								{#if b.network.label}<span class="sub">{b.network.label}</span>{/if}
								<span class="mono sub">{subnetLabel(b.network)}</span>
							</div>
						</foreignObject>
					{/each}

					<!-- Adapter + IP bij elke lijn (boven de bussen, zodat ze leesbaar blijven) -->
					{#each layout.wires as w, i (i)}
						{#if w.label}
							<text class="wire-label mono" x={w.labelX} y={w.labelY} text-anchor={w.anchor}>{w.label}</text>
						{/if}
					{/each}

					<!-- Zelf getekende verbindingen -->
					{#each layout.links as l (l.id)}
						<g class="link" class:hot={hoverLink === l.id}>
							<path class="link-halo" d={l.d} />
							<path class="link-line" d={l.d} />
							<foreignObject x={l.labelX - 70} y={l.labelY - 13} width="140" height="26">
								<div class="link-label"><span>{l.label}</span></div>
							</foreignObject>
						</g>
					{/each}

					<!-- Jouw pc -->
					{#if layout.host}
						{@const h = layout.host}
						<foreignObject x={h.x} y={h.y} width={h.w} height={h.h}>
							<div class="host">
								<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"
									><rect x="2" y="4" width="20" height="13" rx="2"></rect><path d="M8 21h8M12 17v4"></path></svg
								>
								<div>
									<strong>Jouw pc</strong>
									<span class="sub">{host?.hostname ?? 'host'}</span>
								</div>
							</div>
						</foreignObject>
					{/if}

					<!-- VM's -->
					{#each layout.vms as v (v.id)}
						<foreignObject x={v.x} y={v.y} width={SIZES.vmW} height={SIZES.vmH}>
							<button
								class="vm"
								class:selected={first === v.id || pending?.a === v.id || pending?.b === v.id}
								class:off={v.powerState !== 'on'}
								title={drawing ? `${v.name} kiezen` : `${v.name} openen`}
								onclick={() => onVm(v.id)}
							>
								<span class="dot" style:background={POWER_COLOR[v.powerState].dot}></span>
								<span class="vm-text">
									<span class="vm-name">{v.name}</span>
									<span class="sub">
										<span class="visually-hidden">{POWER_LABEL[v.powerState]} · </span>{os.get(v.id) ?? ''}
									</span>
								</span>
								{#if v.router}<span class="router" title="Zit op meerdere netwerken">router</span>{/if}
							</button>
						</foreignObject>
					{/each}
				</svg>
			</div>
		</section>

		{#if links.length}
			<section class="card own">
				<h2>Zelf getekende verbindingen</h2>
				<p class="muted small">
					VM Manager ziet tunnels binnen de VM's niet; deze lijnen teken je zelf. Ze staan alleen op deze pc.
				</p>
				<ul>
					{#each links as l (l.id)}
						{@const hidden = layout.hiddenLinks.some((h) => h.id === l.id)}
						<li onmouseenter={() => (hoverLink = l.id)} onmouseleave={() => (hoverLink = null)}>
							<span class="swatch dashed"></span>
							<span><strong>{nameOf(l.a)}</strong> ↔ <strong>{nameOf(l.b)}</strong></span>
							<span class="tag">{l.label}</span>
							{#if hidden}<span class="muted small">(niet zichtbaar: een van beide staat uit)</span>{/if}
							<button class="btn small danger" onclick={() => removeLink(l.id)} aria-label="Verbinding {l.label} tussen {nameOf(l.a)} en {nameOf(l.b)} verwijderen">Verwijderen</button>
						</li>
					{/each}
				</ul>
			</section>
		{/if}
	{/if}
</main>

<style>
	main {
		width: 100%;
		max-width: 1600px;
		margin: 0 auto;
		padding: 24px 20px;
		display: flex;
		flex-direction: column;
		gap: 16px;
	}
	.head {
		display: flex;
		align-items: flex-end;
		gap: 12px;
		flex-wrap: wrap;
	}
	.head > div {
		margin-right: auto;
		max-width: 760px;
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
	.muted {
		color: var(--muted);
		margin: 0;
	}
	.small {
		font-size: 12px;
	}
	.empty {
		padding: 32px;
		display: flex;
		flex-direction: column;
		align-items: center;
		gap: 12px;
		color: var(--muted);
	}
	.empty p {
		margin: 0;
	}

	/* ---- tekenbord ---- */
	.board {
		overflow: hidden;
	}
	.toolbar {
		display: flex;
		align-items: center;
		gap: 12px;
		flex-wrap: wrap;
		padding: 10px 14px;
		border-bottom: 1px solid var(--border);
		min-height: 52px;
	}
	.spacer {
		flex-grow: 1;
	}
	.legend {
		list-style: none;
		display: flex;
		gap: 16px;
		margin: 0;
		padding: 0;
		font-size: 12px;
		color: var(--text-2);
	}
	.legend li {
		display: flex;
		align-items: center;
		gap: 6px;
	}
	.swatch {
		display: inline-block;
		width: 18px;
		height: 4px;
		border-radius: 2px;
	}
	.swatch.dashed {
		background: repeating-linear-gradient(90deg, var(--accent) 0 5px, transparent 5px 8px);
	}
	.zoom {
		display: flex;
		gap: 4px;
	}
	.zoom .pct {
		min-width: 56px;
		font-variant-numeric: tabular-nums;
	}
	.draw-hint {
		font-size: 13px;
		color: var(--info-fg);
		background: var(--info-bg);
		border: 1px solid var(--info-border);
		padding: 6px 10px;
		border-radius: var(--radius);
	}
	.link-form {
		display: flex;
		gap: 6px;
		align-items: center;
	}
	.link-form input {
		height: 32px;
		padding: 0 10px;
		border: 1px solid var(--border-strong);
		border-radius: var(--radius);
		background: var(--surface);
		color: var(--text);
		font: inherit;
		font-size: 13px;
		width: 180px;
	}
	.link-error {
		color: var(--danger);
		font-size: 13px;
	}

	.canvas {
		overflow: auto;
		max-height: calc(100vh - 230px);
		min-height: 320px;
		background-color: var(--surface);
		background-image: radial-gradient(circle, var(--border) 1px, transparent 1.2px);
		background-size: 22px 22px;
	}
	svg {
		display: block;
	}

	.bus {
		stroke-width: 6;
		stroke-linecap: round;
	}
	.wire {
		fill: none;
		stroke-width: 2;
		opacity: 0.85;
	}
	.wire.extra {
		stroke-dasharray: 2 5;
		stroke-linecap: round;
		stroke-width: 2.5;
	}
	.wire-label {
		font-size: 11px;
		fill: var(--text-2);
		paint-order: stroke;
		stroke: var(--surface);
		stroke-width: 4px;
		stroke-linejoin: round;
	}

	.bus-label {
		display: flex;
		align-items: center;
		gap: 8px;
		height: 30px;
		font-size: 13px;
		white-space: nowrap;
		overflow: hidden;
		color: var(--text);
	}
	.bus-label .badge {
		font-size: 11px;
		font-weight: 600;
		padding: 2px 8px;
		border-radius: 999px;
	}
	.sub {
		color: var(--muted);
		font-size: 12px;
		overflow: hidden;
		text-overflow: ellipsis;
	}

	.host {
		box-sizing: border-box;
		height: 100%;
		display: flex;
		align-items: center;
		gap: 12px;
		padding: 0 16px;
		border-radius: 14px;
		background: var(--text);
		color: var(--surface);
		box-shadow: 0 6px 18px rgb(0 0 0 / 0.18);
	}
	.host > div {
		display: flex;
		flex-direction: column;
		min-width: 0;
	}
	.host .sub {
		color: color-mix(in srgb, var(--surface) 70%, transparent);
		white-space: nowrap;
	}

	.vm {
		box-sizing: border-box;
		width: 100%;
		height: 100%;
		display: flex;
		align-items: center;
		gap: 10px;
		padding: 0 12px;
		border: 1px solid var(--border-strong);
		border-radius: 12px;
		background: var(--surface);
		color: var(--text);
		font: inherit;
		text-align: left;
		cursor: pointer;
		box-shadow: 0 1px 2px rgb(0 0 0 / 0.06), 0 4px 12px rgb(0 0 0 / 0.05);
		transition: border-color 0.12s, box-shadow 0.12s, transform 0.12s;
	}
	.vm:hover {
		border-color: var(--accent);
		transform: translateY(-1px);
		box-shadow: 0 2px 4px rgb(0 0 0 / 0.08), 0 8px 20px rgb(0 0 0 / 0.08);
	}
	.vm:focus-visible {
		outline: 3px solid var(--focus-ring);
		border-color: var(--accent);
	}
	.vm.off {
		background: var(--surface-2);
	}
	.vm.off .vm-name {
		color: var(--muted);
	}
	.drawing .vm {
		cursor: crosshair;
	}
	.vm.selected {
		border: 2px solid var(--accent);
		background: var(--accent-soft);
	}
	.dot {
		flex-shrink: 0;
		width: 10px;
		height: 10px;
		border-radius: 50%;
		box-shadow: 0 0 0 3px color-mix(in srgb, currentColor 0%, var(--surface));
	}
	.vm-text {
		display: flex;
		flex-direction: column;
		min-width: 0;
		flex: 1;
	}
	.vm-name {
		font-weight: 600;
		font-size: 13.5px;
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
	}
	.vm .sub {
		white-space: nowrap;
	}
	.router {
		flex-shrink: 0;
		font-size: 10px;
		font-weight: 700;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		padding: 2px 6px;
		border-radius: 6px;
		color: var(--tag-fg);
		background: var(--tag-bg);
	}

	.link-halo {
		fill: none;
		stroke: var(--surface);
		stroke-width: 8;
	}
	.link-line {
		fill: none;
		stroke: var(--accent);
		stroke-width: 2.5;
		stroke-dasharray: 7 5;
		stroke-linecap: round;
		animation: flow 1.6s linear infinite;
	}
	.link.hot .link-line {
		stroke-width: 4;
	}
	@keyframes flow {
		to {
			stroke-dashoffset: -24;
		}
	}
	@media (prefers-reduced-motion: reduce) {
		.link-line {
			animation: none;
		}
	}
	.link-label {
		display: flex;
		justify-content: center;
		align-items: center;
		height: 100%;
	}
	.link-label span {
		font-size: 12px;
		font-weight: 600;
		padding: 3px 10px;
		border-radius: 999px;
		color: var(--accent);
		background: var(--accent-soft);
		border: 1px solid var(--accent);
		white-space: nowrap;
		overflow: hidden;
		text-overflow: ellipsis;
		max-width: 136px;
		box-sizing: border-box;
	}

	/* ---- lijst eigen verbindingen ---- */
	.own {
		padding: 16px;
		display: flex;
		flex-direction: column;
		gap: 8px;
	}
	.own h2 {
		font-size: 15px;
	}
	.own ul {
		list-style: none;
		margin: 0;
		padding: 0;
		display: flex;
		flex-direction: column;
		gap: 6px;
	}
	.own li {
		display: flex;
		align-items: center;
		gap: 10px;
		padding: 8px 10px;
		border-radius: var(--radius);
		background: var(--surface-2);
		font-size: 13px;
	}
	.own li .btn {
		margin-left: auto;
	}
	.tag {
		font-size: 11px;
		font-weight: 600;
		padding: 2px 8px;
		border-radius: 999px;
		color: var(--accent);
		background: var(--accent-soft);
	}
</style>
