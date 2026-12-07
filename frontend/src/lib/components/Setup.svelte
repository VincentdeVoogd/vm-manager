<script lang="ts">
	// Instelscherm bij de eerste start: gebruiker + wachtwoord van vmrest invullen.
	// De backend test ze eerst tegen vmrest en bewaart ze pas dan in Windows Credential Manager.
	// Het wachtwoord blijft alleen in dit formulier tot het verstuurd is.
	import { api, ApiError } from '#lib/api.ts';
	import type { SetupStatus } from '#lib/types.ts';
	import { untrack } from 'svelte';

	interface Props {
		status: SetupStatus;
		onReady: (status: SetupStatus) => void;
	}
	let { status: initial, onReady }: Props = $props();

	// Bewust alleen de beginwaarde: daarna beheert dit scherm zijn eigen status.
	let status = $state(untrack(() => initial));
	let user = $state(untrack(() => initial.user ?? ''));
	let password = $state('');
	let busy = $state(false);
	let error = $state<string | null>(null);

	const VMREST = '"C:\\Program Files\\VMware\\VMware Workstation\\vmrest.exe" -C';

	function done(next: SetupStatus) {
		status = next;
		if (next.ready) onReady(next);
	}

	async function save(e: SubmitEvent) {
		e.preventDefault();
		busy = true;
		error = null;
		try {
			done(await api.setVmrest(user.trim(), password));
		} catch (err) {
			error = err instanceof ApiError ? err.message : String(err);
		} finally {
			password = '';
			busy = false;
		}
	}

	async function recheck() {
		busy = true;
		error = null;
		try {
			done(await api.getSetup());
		} catch (err) {
			error = err instanceof ApiError ? err.message : String(err);
		} finally {
			busy = false;
		}
	}
</script>

<main class="setup">
	<section class="card" aria-labelledby="setup-title">
		<h1 id="setup-title">VM Manager instellen</h1>
		<p class="lead">
			VM Manager praat met VMware Workstation via <strong>vmrest</strong>, de REST API die bij
			Workstation Pro hoort. Daarvoor zijn de gebruiker en het wachtwoord nodig die je bij het
			instellen van vmrest koos.
		</p>

		{#if status.message}
			<div class="alert {status.vmrest_reachable ? 'info' : 'warning'}" role="status">
				{status.message}
			</div>
		{/if}

		{#if status.vmrest_configured === false || !status.vmrest_reachable}
			<details open={status.vmrest_configured === false}>
				<summary>vmrest nog nooit ingesteld?</summary>
				<ol>
					<li>Open PowerShell (geen admin nodig).</li>
					<li>
						Voer uit: <code class="mono">& {VMREST}</code>
					</li>
					<li>
						Kies een gebruikersnaam en een wachtwoord (minstens 8 tekens, met hoofdletter, cijfer
						en speciaal teken).
					</li>
					<li>Vul ze hieronder in. VM Manager start vmrest daarna zelf.</li>
				</ol>
			</details>
		{/if}

		<form onsubmit={save}>
			<label>
				Gebruiker
				<input
					name="username"
					autocomplete="username"
					required
					maxlength="64"
					bind:value={user}
					disabled={busy}
				/>
			</label>
			<label>
				Wachtwoord
				<input
					name="password"
					type="password"
					autocomplete="current-password"
					required
					maxlength="256"
					bind:value={password}
					disabled={busy}
				/>
			</label>
			{#if error}
				<div class="alert error" role="alert">{error}</div>
			{/if}
			<div class="actions">
				<button class="btn" type="button" onclick={recheck} disabled={busy}>
					Opnieuw controleren
				</button>
				<button class="btn primary" type="submit" disabled={busy || !user.trim() || !password}>
					{busy ? 'Bezig…' : 'Opslaan en verbinden'}
				</button>
			</div>
		</form>
		<p class="note">
			Het wachtwoord wordt bewaard in Windows Credential Manager (onder
			<code>vm-manager-vmrest</code>), niet in een bestand.
		</p>
	</section>
</main>

<style>
	.setup {
		flex-grow: 1;
		display: grid;
		place-items: start center;
		padding: 48px 20px;
	}
	.card {
		width: min(560px, 100%);
		padding: 28px;
		display: flex;
		flex-direction: column;
		gap: 16px;
	}
	h1 {
		margin: 0;
		font-size: 20px;
	}
	.lead,
	.note {
		margin: 0;
		color: var(--text-2);
	}
	.note {
		font-size: 12px;
		color: var(--muted);
	}
	details {
		border: 1px solid var(--border);
		border-radius: var(--radius);
		padding: 10px 14px;
	}
	summary {
		cursor: pointer;
		font-weight: 600;
	}
	ol {
		margin: 10px 0 0;
		padding-left: 20px;
		display: flex;
		flex-direction: column;
		gap: 6px;
	}
	code {
		word-break: break-all;
	}
	form {
		display: flex;
		flex-direction: column;
		gap: 12px;
	}
	label {
		display: flex;
		flex-direction: column;
		gap: 4px;
		font-weight: 500;
	}
	input {
		height: 36px;
		padding: 0 10px;
		border: 1px solid var(--border-strong);
		border-radius: var(--radius);
		background: var(--surface);
	}
	input:focus-visible {
		outline: 0;
		border-color: var(--accent);
		box-shadow: 0 0 0 3px var(--focus-ring);
	}
	.actions {
		display: flex;
		justify-content: flex-end;
		gap: 8px;
	}
</style>
