<script lang="ts">
	import '@fontsource-variable/inter';
	import '@fontsource/jetbrains-mono/400.css';
	import '@fontsource/jetbrains-mono/500.css';
	import '../app.css';
	import favicon from '#lib/assets/favicon.svg';
	import { hasToken } from '#lib/api.ts';
	import { search, vmStore } from '#lib/state.svelte.ts';
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import type { LayoutProps } from './$types';

	let { children }: LayoutProps = $props();
	let searchInput: HTMLInputElement | undefined = $state();

	const nav = [
		{ href: resolve('/machines'), label: 'Machines', match: '/machines' },
		{ href: resolve('/networks'), label: 'Netwerken', match: '/networks' }
	];

	function onKeydown(e: KeyboardEvent) {
		// Ctrl+K: naar de zoekbalk (wordt in mijlpaal 7 een command palette).
		if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
			e.preventDefault();
			searchInput?.focus();
			searchInput?.select();
		}
	}

	function onSearchKeydown(e: KeyboardEvent) {
		if (e.key === 'Escape') {
			search.query = '';
			searchInput?.blur();
		}
		if (e.key === 'Enter') {
			const q = search.query.trim().toLowerCase();
			const hit = vmStore.vms.find((v) => v.name.toLowerCase().includes(q));
			if (q && hit) goto(resolve('/machines/[id]', { id: hit.id }));
		}
	}

	function onSearchInput() {
		// Zoeken filtert de zijbalk; die staat op de Machines-pagina.
		if (!page.url.pathname.startsWith('/machines')) goto(resolve('/machines'));
	}
</script>

<svelte:head>
	<link rel="icon" href={favicon} />
	<title>VM Manager</title>
</svelte:head>

<svelte:window onkeydown={onKeydown} />

<div class="app">
	<header>
		<a class="brand" href={resolve('/machines')}>
			<svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#1d4ed8" stroke-width="2" aria-hidden="true"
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
		<label class="search">
			<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"
				><circle cx="11" cy="11" r="7"></circle><path d="m20 20-3.5-3.5"></path></svg
			>
			<span class="visually-hidden">Zoek een VM</span>
			<input
				bind:this={searchInput}
				bind:value={search.query}
				oninput={onSearchInput}
				onkeydown={onSearchKeydown}
				placeholder="Zoek een VM…"
				autocomplete="off"
				spellcheck="false"
			/>
			<kbd>Ctrl K</kbd>
		</label>
	</header>

	{#if !hasToken}
		<div class="alert warning token" role="alert">
			<strong>Geen API-token ingesteld.</strong> Zet <code>VITE_API_TOKEN</code> in
			<code>frontend/.env.local</code> (zelfde waarde als <code>VMM_API_TOKEN</code> van de backend)
			en herstart <code>npm run dev</code>.
		</div>
	{/if}

	{@render children()}
</div>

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
	.search:focus-within {
		border-color: var(--accent);
		box-shadow: 0 0 0 3px #dbeafe;
	}
	.search input {
		border: 0;
		outline: 0;
		flex-grow: 1;
		background: transparent;
		color: var(--text);
		min-width: 0;
	}
	kbd {
		font-family: var(--font);
		font-size: 11px;
		border: 1px solid var(--border-strong);
		border-radius: 4px;
		padding: 1px 5px;
		color: var(--muted);
	}
	.token {
		margin: 12px 20px 0;
	}
</style>
