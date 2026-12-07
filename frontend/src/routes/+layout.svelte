<script lang="ts">
	import '@fontsource-variable/inter';
	import '@fontsource/jetbrains-mono/400.css';
	import '@fontsource/jetbrains-mono/500.css';
	import '../app.css';
	import favicon from '#lib/assets/favicon.svg';
	import { onMount } from 'svelte';
	import { api, ApiError, hasToken } from '#lib/api.ts';
	import CommandPalette from '#lib/components/CommandPalette.svelte';
	import Setup from '#lib/components/Setup.svelte';
	import { waitForSetup } from '#lib/startup.ts';
	import { initRuntime } from '#lib/runtime.ts';
	import { applyTheme, readTheme, THEMES, type Theme } from '#lib/theme.ts';
	import type { SetupStatus } from '#lib/types.ts';
	import { liveStatus } from '#lib/live.svelte.ts';
	import { vmStore } from '#lib/state.svelte.ts';
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import type { LayoutProps } from './$types';

	let { children }: LayoutProps = $props();
	let paletteOpen = $state(false);
	let theme = $state<Theme>(readTheme());
	$effect(() => applyTheme(theme));
	// starting → (setup →) ready. In de desktop-app start de backend net tegelijk met het venster.
	let phase = $state<'starting' | 'setup' | 'ready' | 'error'>('starting');
	let setup = $state<SetupStatus | null>(null);
	let startError = $state<string | null>(null);
	let desktop = $state(false);
	let browserBusy = $state(false);
	let browserError = $state<string | null>(null);

	async function openInBrowser(path = '/') {
		browserBusy = true;
		browserError = null;
		try {
			await api.openInBrowser(path);
		} catch (err) {
			browserError = err instanceof Error ? err.message : String(err);
		} finally {
			browserBusy = false;
		}
	}

	const nav = [
		{ href: resolve('/machines'), label: 'Machines', match: '/machines' },
		{ href: resolve('/networks'), label: 'Netwerken', match: '/networks' },
		{ href: resolve('/topology'), label: 'Topologie', match: '/topology' }
	];

	function startApp() {
		phase = 'ready';
		vmStore.refresh(); // meteen een lijst, ook als de WebSocket nog verbindt
		liveStatus.start();
	}

	async function boot() {
		phase = 'starting';
		startError = null;
		try {
			desktop = (await initRuntime()).desktop;
			if (!hasToken()) return startApp(); // dev zonder token: toon de waarschuwing hieronder
			setup = await waitForSetup(() => api.getSetup());
			if (setup.ready) startApp();
			else phase = 'setup';
		} catch (err) {
			startError = err instanceof ApiError || err instanceof Error ? err.message : String(err);
			phase = 'error';
		}
	}

	onMount(() => {
		boot();
		return () => liveStatus.stop();
	});

	// ---- Desktop-app: rechtsklik / middelklik op links ----
	// Het venster kent geen tabbladen: "In nieuw tabblad openen" van WebView2 doet niets.
	// Daarom een eigen menu op links (Openen / Openen in browser), en elders geen menu,
	// behalve in invoervelden en op geselecteerde tekst (knippen, kopiëren, plakken).
	let linkMenu = $state<{ x: number; y: number; href: string } | null>(null);

	function appLink(target: EventTarget | null): string | null {
		const a = (target as Element | null)?.closest?.('a[href^="/"]');
		return a?.getAttribute('href') ?? null;
	}

	function onContextMenu(e: MouseEvent) {
		if (!desktop || e.defaultPrevented) return; // console: noVNC stuurt rechtsklik naar de VM
		const target = e.target as Element;
		const href = appLink(target);
		if (href) {
			e.preventDefault();
			linkMenu = {
				x: Math.min(e.clientX, window.innerWidth - 220),
				y: Math.min(e.clientY, window.innerHeight - 90),
				href
			};
			return;
		}
		if (target.closest('input, textarea, select, [contenteditable="true"]')) return;
		if (window.getSelection()?.toString()) return;
		e.preventDefault();
	}

	function onAuxClick(e: MouseEvent) {
		// Middelklik op een link = "in nieuw tabblad" → in de browser openen.
		const href = desktop && e.button === 1 ? appLink(e.target) : null;
		if (!href) return;
		e.preventDefault();
		openInBrowser(href);
	}

	function onLinkClick(e: MouseEvent) {
		// Ctrl/Shift+klik op een link zou een nieuw venster openen; in de app → browser.
		const href = desktop && (e.ctrlKey || e.shiftKey || e.metaKey) ? appLink(e.target) : null;
		if (!href) return;
		e.preventDefault();
		openInBrowser(href);
	}

	function closeLinkMenu(e: Event) {
		if (linkMenu && !(e.target as Element).closest?.('.link-menu')) linkMenu = null;
	}

	function onKeydown(e: KeyboardEvent) {
		if (linkMenu && e.key === 'Escape') {
			linkMenu = null;
			return;
		}
		// Ctrl+K (Cmd+K op een Mac): command palette. Niet als de VM-console de toetsen
		// krijgt: daar hoort Ctrl+K bij de VM (noVNC vangt het dan zelf af).
		if (e.defaultPrevented) return;
		if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
			e.preventDefault();
			paletteOpen = true;
		}
	}
</script>

<svelte:head>
	<link rel="icon" href={favicon} />
	<title>VM Manager</title>
</svelte:head>

<svelte:window
	onkeydown={onKeydown}
	oncontextmenu={onContextMenu}
	onauxclick={onAuxClick}
	onclickcapture={onLinkClick}
	onpointerdowncapture={closeLinkMenu}
	onblur={() => (linkMenu = null)}
	onresize={() => (linkMenu = null)}
/>

{#if linkMenu}
	{@const href = linkMenu.href}
	<div class="link-menu" role="menu" style:left="{linkMenu.x}px" style:top="{linkMenu.y}px">
		<button
			role="menuitem"
			type="button"
			onclick={() => {
				linkMenu = null;
				goto(href);
			}}>Openen</button
		>
		<button
			role="menuitem"
			type="button"
			onclick={() => {
				linkMenu = null;
				openInBrowser(href);
			}}>Openen in browser</button
		>
	</div>
{/if}

<div class="app">
	<header>
		<a class="brand" href={resolve('/machines')}>
			<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="var(--accent)" stroke-width="2" aria-hidden="true"
				><rect x="3" y="4" width="18" height="12" rx="2"></rect><path d="M8 20h8M12 16v4"></path></svg
			>
			VM Manager
		</a>
		<nav aria-label="Hoofdmenu">
			{#each nav as item (item.href)}
				<a
					href={item.href}
					aria-current={page.url.pathname.startsWith(item.match) ? 'page' : undefined}>{item.label}</a
				>
			{/each}
		</nav>
		<div class="spacer"></div>
		<button
			class="search"
			type="button"
			aria-haspopup="dialog"
			aria-keyshortcuts="Control+K"
			onclick={() => (paletteOpen = true)}
		>
			<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"
				><circle cx="11" cy="11" r="7"></circle><path d="m20 20-3.5-3.5"></path></svg
			>
			<span class="placeholder">Zoek een VM of actie…</span>
			<kbd>Ctrl K</kbd>
		</button>
		{#if desktop && phase === 'ready'}
			<button
				class="btn open-browser"
				type="button"
				onclick={() => openInBrowser(page.url.pathname)}
				disabled={browserBusy}
				title="Open deze pagina in je standaardbrowser (eenmalige inloglink, 60 s geldig)"
			>
				<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"
					><path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5"></path></svg
				>
				Openen in browser
			</button>
		{/if}
		<label class="theme">
			<span class="visually-hidden">Thema</span>
			<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"
				><path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"></path></svg
			>
			<select bind:value={theme} aria-label="Thema">
				{#each THEMES as t (t.value)}
					<option value={t.value}>{t.label}</option>
				{/each}
			</select>
		</label>
	</header>

	{#if phase === 'starting'}
		<p class="center" role="status">VM Manager start…</p>
	{:else if phase === 'error'}
		<div class="center">
			<div class="alert error" role="alert">
				<strong>Kan de backend niet bereiken.</strong>
				{startError}
			</div>
			<button class="btn" type="button" onclick={boot}>Opnieuw proberen</button>
		</div>
	{:else if phase === 'setup' && setup}
		<Setup status={setup} onReady={startApp} />
	{:else}
		{#if browserError}
			<div class="alert error token" role="alert">{browserError}</div>
		{/if}
		{#if !hasToken() && !import.meta.env.DEV}
			<div class="alert warning token" role="alert">
				<strong>Niet ingelogd.</strong> Open VM Manager in de browser via de knop
				<strong>Openen in browser</strong> in de desktop-app.
			</div>
		{:else if !hasToken()}
			<div class="alert warning token" role="alert">
				<strong>Geen API-token ingesteld.</strong> Zet <code>VITE_API_TOKEN</code> in
				<code>frontend/.env.local</code> (zelfde waarde als <code>VMM_API_TOKEN</code> van de
				backend) en herstart <code>npm run dev</code>.
			</div>
		{/if}

		{@render children()}
	{/if}
</div>

{#if paletteOpen && phase === 'ready'}
	<CommandPalette onClose={() => (paletteOpen = false)} />
{/if}

<style>
	.app {
		min-height: 100vh;
		display: flex;
		flex-direction: column;
	}
	header {
		min-height: 56px;
		padding: 0 20px;
		background: var(--surface);
		border-bottom: 1px solid var(--border);
		display: flex;
		align-items: center;
		gap: 16px;
		flex-wrap: wrap;
		position: sticky;
		top: 0;
		z-index: 10;
	}
	.brand {
		display: flex;
		align-items: center;
		gap: 10px;
		font-weight: 700;
		font-size: 16px;
		color: var(--text);
		text-decoration: none;
	}
	nav {
		display: flex;
		gap: 4px;
	}
	nav a {
		padding: 8px 12px;
		border-radius: var(--radius);
		color: var(--text-2);
		font-weight: 500;
		text-decoration: none;
	}
	nav a:hover {
		background: var(--surface-2);
		color: var(--text);
	}
	nav a[aria-current='page'] {
		background: var(--accent-soft);
		color: var(--accent);
		font-weight: 600;
	}
	.spacer {
		flex-grow: 1;
	}
	.search {
		display: flex;
		align-items: center;
		gap: 8px;
		padding: 0 12px;
		height: 36px;
		border: 1px solid var(--border-strong);
		border-radius: var(--radius);
		color: var(--subtle);
		font-size: 13px;
		min-width: 260px;
	}
	.search {
		background: var(--surface);
		font: inherit;
		font-size: 13px;
		cursor: pointer;
	}
	.search:hover {
		border-color: var(--accent);
	}
	.search:focus-visible {
		outline: 0;
		border-color: var(--accent);
		box-shadow: 0 0 0 3px var(--focus-ring);
	}
	.placeholder {
		flex-grow: 1;
		text-align: left;
		color: var(--muted);
	}
	kbd {
		font-family: var(--font);
		font-size: 11px;
		border: 1px solid var(--border-strong);
		border-radius: 4px;
		padding: 1px 5px;
		color: var(--muted);
	}
	.link-menu {
		position: fixed;
		z-index: 100;
		min-width: 200px;
		padding: 4px;
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: var(--radius);
		box-shadow: 0 10px 30px rgb(0 0 0 / 0.25);
		display: flex;
		flex-direction: column;
	}
	.link-menu button {
		padding: 7px 10px;
		border: 0;
		border-radius: 6px;
		background: none;
		color: var(--text);
		font: inherit;
		font-size: 13px;
		text-align: left;
		cursor: pointer;
	}
	.link-menu button:hover,
	.link-menu button:focus-visible {
		background: var(--accent-soft);
	}
	.open-browser {
		display: inline-flex;
		align-items: center;
		gap: 6px;
		height: 36px;
		white-space: nowrap;
	}
	.theme {
		display: flex;
		align-items: center;
		gap: 6px;
		height: 36px;
		padding: 0 4px 0 10px;
		border: 1px solid var(--border-strong);
		border-radius: var(--radius);
		color: var(--muted);
	}
	.theme select {
		border: 0;
		background: transparent;
		color: var(--text);
		font: inherit;
		font-size: 13px;
		height: 32px;
		cursor: pointer;
	}
	.theme:focus-within {
		border-color: var(--accent);
		box-shadow: 0 0 0 3px var(--focus-ring);
	}
	.theme select:focus-visible {
		outline: 0;
	}
	.token {
		margin: 12px 20px 0;
	}
	.center {
		margin: 64px auto;
		display: flex;
		flex-direction: column;
		align-items: center;
		gap: 12px;
		color: var(--muted);
		max-width: 560px;
		padding: 0 20px;
	}
</style>
