<script lang="ts">
	// VNC-console met noVNC. VNC gebruikt een absolute muis: geen "muis vangen" en geen
	// Ctrl+Alt om los te komen. Het toetsenbord gaat alleen naar de VM als de console focus heeft.
	import RFB from '@novnc/novnc';
	import { api, ApiError } from '#lib/api.ts';
	import { backendLocation, runtime } from '#lib/runtime.ts';
	import {
		comboEvents,
		KEY_COMBOS,
		KEYBOARD_MODES,
		keysymFor,
		SCALE_OPTIONS,
		validScale,
		wsUrl,
		type Combo,
		type KeyboardMode,
		type ScaleMode
	} from '#lib/console.ts';
	import { actionsFor, type ActionButton } from '#lib/format.ts';
	import {
		actionsFor as guestActionsFor,
		FAMILY_LABEL,
		GUEST_LAYOUTS,
		guestFamily,
		MAX_PASTE,
		pasteEvents,
		typeEvents,
		type GuestAction,
		type GuestLayout
	} from '#lib/guest.ts';
	import { useNativeCursor } from '#lib/native-cursor.ts';
	import type { VMDetail } from '#lib/types.ts';
	import { onMount, type Snippet } from 'svelte';

	interface Props {
		vm: VMDetail;
		busy: boolean;
		onAction: (button: ActionButton) => void;
		onChanged: () => Promise<void>;
		foot?: Snippet;
		/** In een tegel (VM's naast elkaar): vul de tegel i.p.v. de rest van het venster. */
		fill?: boolean;
	}
	let { vm, busy, onAction, onChanged, foot, fill = false }: Props = $props();

	type Status = 'idle' | 'connecting' | 'connected' | 'closed';

	let rootEl = $state<HTMLElement>();
	let screenEl = $state<HTMLDivElement>();
	let rfb: RFB | null = null;
	let status = $state<Status>('idle');
	let statusMsg = $state<string | null>(null);
	let needPassword = $state(false);
	let passwordInput = $state('');
	let attempt = $state(0); // verhogen = opnieuw verbinden
	let keyboardInVm = $state(false);
	let fullscreen = $state(false);
	let wrapEl = $state<HTMLDivElement>();
	let footEl = $state<HTMLDivElement>();
	let fitHeight = $state<number | null>(null);
	let keysOpen = $state(false);
	let guestOpen = $state(false);
	let guestNote = $state<{ text: string; error?: boolean } | null>(null);
	let typing = $state(false);
	let toggling = $state(false);
	let toggleError = $state<string | null>(null);

	let scale = $state<ScaleMode>(validScale(readPref<unknown>('vmm.console.scale', 'fit')));
	let autoRelease = $state(readPref<boolean>('vmm.console.autoRelease', true));
	let keyboardMode = $state<KeyboardMode>(readPref<KeyboardMode>('vmm.console.keyboard', 'physical'));

	const vmId = $derived(vm.id);
	const running = $derived(vm.power_state === 'on' || vm.power_state === 'paused');
	const canConnect = $derived(vm.console.enabled && running);
	const isOff = $derived(vm.power_state === 'off');

	function readPref<T>(key: string, fallback: T): T {
		try {
			const raw = localStorage.getItem(key);
			return raw === null ? fallback : (JSON.parse(raw) as T);
		} catch {
			return fallback;
		}
	}
	$effect(() => localStorage.setItem('vmm.console.scale', JSON.stringify(scale)));
	$effect(() => localStorage.setItem('vmm.console.autoRelease', JSON.stringify(autoRelease)));
	$effect(() => localStorage.setItem('vmm.console.keyboard', JSON.stringify(keyboardMode)));

	// Indeling van de gast, per VM onthouden (US tot je hem zelf op BE zet).
	let guestLayouts = $state<Record<string, GuestLayout>>(
		readPref<Record<string, GuestLayout>>('vmm.guest.layouts', {})
	);
	const guestLayout = $derived<GuestLayout>(guestLayouts[vm.id] ?? 'us');
	$effect(() => localStorage.setItem('vmm.guest.layouts', JSON.stringify(guestLayouts)));
	const guestActions = $derived(guestActionsFor(guestFamily(vm.guest_os)));
	function setGuestLayout(layout: GuestLayout) {
		guestLayouts = { ...guestLayouts, [vm.id]: layout };
	}
	// De <>-toets heeft in de modus 'fysiek' onze toetsentabel in de .vmx nodig.
	const keymapMissing = $derived(
		keyboardMode === 'physical' && vm.console.enabled && !vm.console.physical_keymap
	);

	// ---- schaal ----
	// noVNC kent alleen "passend" (scaleViewport) of 100%. Voor 150% vervangen we zijn
	// interne _updateScale, zodat de vaste schaal ook blijft na een resolutiewissel in de gast.
	// Getest met noVNC 1.7.0 (versie staat vast in package.json).
	type RfbInternals = {
		_updateScale: () => void;
		_display: { scale: number };
		_fixScrollbars: () => void;
	};
	let fixedScale: number | null = null;

	function hookScale(r: RFB) {
		const internal = r as unknown as RfbInternals;
		const original = internal._updateScale.bind(r);
		internal._updateScale = () => {
			if (fixedScale === null) return original();
			internal._display.scale = fixedScale;
			internal._fixScrollbars();
		};
	}

	function applyScale(r: RFB, mode: ScaleMode) {
		fixedScale = mode === 'fit' ? null : mode;
		r.scaleViewport = mode === 'fit';
		(r as unknown as RfbInternals)._updateScale();
	}

	$effect(() => {
		const mode = scale;
		if (rfb && status === 'connected') applyScale(rfb, mode);
	});

	// ---- toetsenbord ----
	// noVNC bepaalt per toetsaanslag een keysym en roept dan _keyboard.onkeyevent aan. Daar
	// zetten we die keysym om (zie keysymFor in console.ts). Zo blijft alles van noVNC zelf
	// werken: AltGr-detectie op Windows, NumLock/CapsLock gelijk houden, toetsen loslaten bij
	// focusverlies. Bij loslaten sturen we dezelfde keysym als bij indrukken, ook als je de
	// modus intussen wisselde. Getest met noVNC 1.7.0.
	type KeyEventFn = (
		keysym: number | null,
		code: string,
		down: boolean,
		numlock?: boolean | null,
		capslock?: boolean | null
	) => void;
	type KeyboardInternals = { _keyboard: { onkeyevent: KeyEventFn } };

	function hookKeyboard(r: RFB) {
		const keyboard = (r as unknown as KeyboardInternals)._keyboard;
		const original = keyboard.onkeyevent;
		const pressed = new Map<string, number | null>();
		keyboard.onkeyevent = (keysym, code, down, numlock, capslock) => {
			let sent: number | null;
			if (down) {
				sent = pressed.get(code) ?? keysymFor(keyboardMode, code, keysym);
				pressed.set(code, sent);
			} else {
				sent = pressed.has(code) ? (pressed.get(code) ?? null) : keysymFor(keyboardMode, code, keysym);
				pressed.delete(code);
			}
			if (sent !== null) original(sent, code, down, numlock, capslock);
		};
	}

	// ---- verbinden ----
	function disconnect() {
		const r = rfb;
		rfb = null;
		keyboardInVm = false;
		r?.disconnect();
	}

	async function connect(id: string, isCancelled: () => boolean) {
		status = 'connecting';
		statusMsg = null;
		needPassword = false;
		try {
			const session = await api.consoleSession(id);
			if (isCancelled() || !screenEl) return;
			const r = new RFB(screenEl, wsUrl(session.ws_path, backendLocation(runtime(), location)), {
				credentials: session.password ? { password: session.password } : undefined,
				wsProtocols: ['binary']
			});
			useNativeCursor(r);
			hookScale(r);
			hookKeyboard(r);
			r.background = '#0b1220';
			r.focusOnClick = true;
			r.addEventListener('connect', () => {
				status = 'connected';
				applyScale(r, scale);
			});
			r.addEventListener('disconnect', (e) => {
				if (rfb !== r && rfb !== null) return; // oude verbinding
				const clean = (e as CustomEvent<{ clean: boolean }>).detail.clean;
				rfb = null;
				keyboardInVm = false;
				status = 'closed';
				statusMsg ??= clean
					? 'Verbinding gesloten.'
					: 'Verbinding verbroken. Draait de VM nog, en is VNC actief sinds de laatste start?';
			});
			r.addEventListener('credentialsrequired', () => {
				needPassword = true;
			});
			r.addEventListener('securityfailure', (e) => {
				const reason = (e as CustomEvent<{ reason?: string }>).detail.reason;
				statusMsg = `VNC weigerde de aanmelding${reason ? `: ${reason}` : ''}.`;
			});
			rfb = r;
		} catch (e) {
			if (isCancelled()) return;
			status = 'closed';
			statusMsg = e instanceof ApiError ? e.message : String(e);
		}
	}

	$effect(() => {
		if (!canConnect || !screenEl) return;
		const id = vmId;
		void attempt;
		let cancelled = false;
		connect(id, () => cancelled);
		return () => {
			cancelled = true;
			disconnect();
			status = 'idle';
		};
	});

	function sendPassword(event: SubmitEvent) {
		event.preventDefault();
		if (!rfb || !passwordInput) return;
		rfb.sendCredentials({ password: passwordInput });
		passwordInput = '';
		needPassword = false;
	}

	// ---- toetsenbord / muis ----
	function sendCombo(combo: Combo) {
		keysOpen = false;
		if (!rfb) return;
		for (const { key, down } of comboEvents(combo.keys)) rfb.sendKey(key.keysym, key.code, down);
		rfb.focus();
	}

	const pause = (ms: number) => new Promise((r) => setTimeout(r, ms));

	async function runGuestAction(action: GuestAction) {
		guestOpen = false;
		guestNote = null;
		if (action.mountTools) {
			try {
				await api.mountTools(vm.id);
				guestNote = { text: `Tools-cd gekoppeld. ${action.note}` };
			} catch (err) {
				guestNote = { text: err instanceof Error ? err.message : String(err), error: true };
			}
			return;
		}
		if (!rfb || !action.command) return;
		let events;
		try {
			events = typeEvents(action.command, guestLayout);
		} catch (err) {
			guestNote = { text: err instanceof Error ? err.message : String(err), error: true };
			return;
		}
		typing = true;
		rfb.focus();
		try {
			// Rustig typen: sommige gasten (tekstconsole) missen anders toetsen.
			for (const { key, down } of events) {
				rfb.sendKey(key.keysym, key.code, down);
				if (!down) await pause(12);
			}
		} finally {
			typing = false;
		}
		guestNote = {
			text:
				`Getypt, nog niet uitgevoerd: controleer het commando en druk zelf op Enter. ${action.note}` +
				(action.kind === 'keyboard' ? ' Zet daarna "Gast typt in" op BE.' : '')
		};
		rfb.focus();
	}

	// ---- plakken (zonder VMware Tools: als toetsaanslagen) ----
	let pasteOpen = $state(false);
	let pasteText = $state('');
	let pasteEl = $state<HTMLTextAreaElement>();
	let typed = $state(0);
	let stopTyping = false;
	const pastePlan = $derived(pasteEvents(pasteText.slice(0, MAX_PASTE), guestLayout));
	const pasteChars = $derived(pastePlan.chars);

	async function openPaste() {
		keysOpen = false;
		guestOpen = false;
		if (pasteOpen) {
			pasteOpen = false;
			return;
		}
		pasteOpen = true;
		try {
			// Lukt niet overal (toestemming); dan plak je zelf met Ctrl+V in het tekstvak.
			pasteText = await navigator.clipboard.readText();
		} catch {
			pasteText = '';
		}
		pasteEl?.focus();
		pasteEl?.select();
	}

	async function typePaste() {
		if (!rfb || !pasteChars) return;
		const { events } = pastePlan;
		pasteOpen = false;
		guestNote = null;
		typing = true;
		typed = 0;
		stopTyping = false;
		rfb.focus();
		try {
			for (const { key, down } of events) {
				if (stopTyping || !rfb) break;
				rfb.sendKey(key.keysym, key.code, down);
				if (!down && !key.code.startsWith('Shift') && key.code !== 'AltRight') {
					typed++;
					await pause(12);
				}
			}
		} finally {
			// Nooit een Shift of AltGr ingedrukt laten na stoppen.
			rfb?.sendKey(0xffe1, 'ShiftLeft', false);
			rfb?.sendKey(0xffea, 'AltRight', false);
			typing = false;
		}
		if (stopTyping) guestNote = { text: `Gestopt na ${typed} van ${pasteChars} tekens.` };
		rfb?.focus();
	}

	function onPointerLeave(e: PointerEvent) {
		// "Muis automatisch vrijgeven": verlaat de muis de console, dan gaat ook het
		// toetsenbord terug naar de app (geen Ctrl+Alt nodig).
		// Niet tijdens een klik/sleep: noVNC legt dan een capture-element over de pagina
		// (noVNC_mouse_capture_elem), waardoor de browser een pointerleave stuurt terwijl
		// de muis gewoon boven de console staat.
		const related = e.relatedTarget as Element | null;
		if (e.buttons !== 0 || related?.id === 'noVNC_mouse_capture_elem') return;
		if (autoRelease && rfb && keyboardInVm) rfb.blur();
	}

	// Menu's sluiten bij elke klik ergens anders. Via pointerdown in de capture-fase: het
	// console-beeld (noVNC) vangt muisklikken zelf af, waardoor een gewone 'click' het venster
	// niet altijd bereikt (o.a. in de desktop-app).
	function onWindowPointerDown(e: PointerEvent) {
		const target = e.target as Element;
		if (keysOpen && !target.closest('.keys')) keysOpen = false;
		if (guestOpen && !target.closest('.guest')) guestOpen = false;
		if (pasteOpen && !target.closest('.paste')) pasteOpen = false;
	}

	function onWindowKeydown(e: KeyboardEvent) {
		if (e.key === 'Escape') {
			keysOpen = false;
			guestOpen = false;
			pasteOpen = false;
		}
	}

	// ---- volledig scherm ----
	// Het beeld vult de rest van het venster (geen witruimte op grote schermen): hoogte =
	// van de bovenkant van het beeld tot onderaan, min de voetbalk. Opnieuw meten als het
	// venster of de pagina erboven verandert (bv. een melding die verschijnt).
	const MIN_SCREEN_HEIGHT = 360;
	const BOTTOM_MARGIN = 20;
	function measure() {
		if (!wrapEl) return;
		const top = wrapEl.getBoundingClientRect().top + window.scrollY;
		const foot = footEl?.offsetHeight ?? 0;
		const available = window.innerHeight - top - foot - BOTTOM_MARGIN;
		fitHeight = Math.max(MIN_SCREEN_HEIGHT, Math.round(available));
	}

	onMount(() => {
		measure();
		window.addEventListener('resize', measure);
		const observer = new ResizeObserver(() => measure());
		observer.observe(document.body);
		return () => {
			window.removeEventListener('resize', measure);
			observer.disconnect();
		};
	});

	onMount(() => {
		const handler = () => (fullscreen = document.fullscreenElement === rootEl);
		document.addEventListener('fullscreenchange', handler);
		return () => document.removeEventListener('fullscreenchange', handler);
	});
	function toggleFullscreen() {
		if (document.fullscreenElement) document.exitFullscreen();
		else rootEl?.requestFullscreen().catch(() => {});
	}

	// ---- VNC aan/uit (wijzigt de .vmx) ----
	async function enableConsole() {
		const msg =
			`VNC-console inschakelen voor "${vm.name}"?\n\n` +
			'De app past de .vmx aan (eerst wordt er een backup gemaakt):\n' +
			'• VNC aan, alleen bereikbaar op 127.0.0.1\n' +
			'• een vrije poort en een willekeurig wachtwoord\n\n' +
			'Daarna start je de VM en verschijnt het scherm hier.';
		if (!window.confirm(msg)) return;
		await changeConsole(() => api.enableConsole(vm.id));
	}

	async function updateKeymap() {
		const msg =
			`Toetsentabel instellen voor "${vm.name}"?

` +
			'De app voegt RemoteDisplay.vnc.keyMapFile toe aan de .vmx (eerst een backup). ' +
			'Poort en wachtwoord blijven gelijk.';
		if (!window.confirm(msg)) return;
		await changeConsole(() => api.enableConsole(vm.id));
	}

	async function disableConsole() {
		if (!window.confirm(`VNC-console uitschakelen voor "${vm.name}"? (.vmx wordt aangepast, met backup)`))
			return;
		await changeConsole(() => api.disableConsole(vm.id));
	}

	async function changeConsole(fn: () => Promise<unknown>) {
		toggling = true;
		toggleError = null;
		try {
			await fn();
			await onChanged();
		} catch (e) {
			toggleError = e instanceof ApiError ? e.message : String(e);
		} finally {
			toggling = false;
		}
	}

	const startButton = actionsFor('off')[0];
	const startInVmware = actionsFor('off')[1];
</script>

<svelte:window onpointerdowncapture={onWindowPointerDown} onkeydown={onWindowKeydown} />

<section class="console" class:fullscreen class:fill bind:this={rootEl} aria-label="Console van {vm.name}">
	<div class="console-bar">
		<div class="scale" role="group" aria-label="Schaal">
			{#each SCALE_OPTIONS as opt (opt.label)}
				<button
					class="seg"
					aria-pressed={scale === opt.mode}
					disabled={status !== 'connected'}
					onclick={() => (scale = opt.mode)}>{opt.label}</button
				>
			{/each}
		</div>

		<div class="scale" role="group" aria-label="Toetsenbord">
			{#each KEYBOARD_MODES as opt (opt.mode)}
				<button
					class="seg"
					title={opt.title}
					aria-pressed={keyboardMode === opt.mode}
					onclick={() => {
						keyboardMode = opt.mode;
						rfb?.focus();
					}}>{opt.label}</button
				>
			{/each}
		</div>

		<label
			class="toggle"
			title="Muis automatisch vrijgeven: verlaat de muis de console, dan gaat het toetsenbord terug naar de app"
		>
			<input type="checkbox" bind:checked={autoRelease} />
			Muis vrijgeven
		</label>

		<div class="bar-right">
			{#if typing && typed > 0}
				<button class="bar-btn" onclick={() => (stopTyping = true)}>Stop typen ({typed}/{pasteChars})</button>
			{/if}
			<div class="keys guest">
				<button
					class="bar-btn"
					aria-haspopup="menu"
					aria-expanded={guestOpen}
					disabled={status !== 'connected' || typing}
					title="Commando's in de VM laten typen: toetsenbord op Belgisch, VMware Tools installeren"
					onclick={() => {
						keysOpen = false;
						pasteOpen = false;
						guestOpen = !guestOpen;
					}}>{typing ? 'Bezig met typen…' : 'Gast instellen ▾'}</button
				>
				{#if guestOpen}
					<div class="menu guest-menu" role="menu">
						<div class="layout-row" role="group" aria-label="Indeling van de gast">
							<span>Gast typt in</span>
							{#each GUEST_LAYOUTS as opt (opt.layout)}
								<button
									class="seg small"
									title={opt.title}
									aria-pressed={guestLayout === opt.layout}
									onclick={() => setGuestLayout(opt.layout)}>{opt.label}</button
								>
							{/each}
						</div>
						{#each guestActions as action, i (action.id)}
							{#if i === 0 || guestActions[i - 1].family !== action.family}
								<div class="menu-group" role="presentation">{FAMILY_LABEL[action.family]}</div>
							{/if}
							<button role="menuitem" class="menu-item stacked" onclick={() => runGuestAction(action)}>
								<span>{action.label}</span>
								{#if action.command}<code class="menu-cmd">{action.command}</code>{/if}
								<span class="menu-hint">{action.note}</span>
							</button>
						{/each}
					</div>
				{/if}
			</div>
			<div class="keys">
				<button
					class="bar-btn"
					aria-haspopup="menu"
					aria-expanded={keysOpen}
					disabled={status !== 'connected'}
					onclick={() => {
						guestOpen = false;
						pasteOpen = false;
						keysOpen = !keysOpen;
					}}>Toetsen ▾</button
				>
				{#if keysOpen}
					<div class="menu" role="menu">
						{#each KEY_COMBOS as group (group.group)}
							<div class="menu-group" role="presentation">{group.group}</div>
							{#each group.combos as combo (combo.label)}
								<button role="menuitem" class="menu-item" onclick={() => sendCombo(combo)}>
									<span>{combo.label}</span>
									{#if combo.hint}<span class="menu-hint">{combo.hint}</span>{/if}
								</button>
							{/each}
						{/each}
					</div>
				{/if}
			</div>
			<div class="keys paste">
				<button
					class="bar-btn"
					aria-haspopup="dialog"
					aria-expanded={pasteOpen}
					disabled={status !== 'connected' || typing}
					title="Tekst van je pc in de VM plakken: werkt zonder VMware Tools (wordt getypt)"
					onclick={openPaste}>Plakken ▾</button
				>
				{#if pasteOpen}
					<div class="menu paste-menu" role="dialog" aria-label="Tekst in de VM plakken">
						<label class="paste-label" for="paste-{vm.id}">
							Wordt in de VM getypt, waar de cursor staat (geen VMware Tools nodig).
						</label>
						<textarea
							id="paste-{vm.id}"
							class="paste-text"
							rows="6"
							spellcheck="false"
							placeholder="Plak hier je tekst (Ctrl+V)"
							bind:this={pasteEl}
							bind:value={pasteText}
						></textarea>
						<div class="layout-row" role="group" aria-label="Indeling van de gast">
							<span>Gast typt in</span>
							{#each GUEST_LAYOUTS as opt (opt.layout)}
								<button
									class="seg small"
									title={opt.title}
									aria-pressed={guestLayout === opt.layout}
									onclick={() => setGuestLayout(opt.layout)}>{opt.label}</button
								>
							{/each}
							<small class="paste-count">{pasteChars} tekens</small>
						</div>
						{#if pasteText.length > MAX_PASTE}
							<p class="paste-warn">Te lang: alleen de eerste {MAX_PASTE} tekens worden getypt.</p>
						{/if}
						{#if pastePlan.enters > 0}
							<p class="paste-warn">
								Bevat {pastePlan.enters}× Enter: in een terminal wordt elke regel meteen uitgevoerd.
							</p>
						{/if}
						{#if pastePlan.skipped.length}
							<p class="paste-warn">
								Niet te typen in deze indeling, wordt overgeslagen: {pastePlan.skipped.join(' ')}
							</p>
						{/if}
						<div class="paste-actions">
							<button class="btn small" onclick={() => (pasteOpen = false)}>Annuleren</button>
							<button class="btn small primary" disabled={!pasteChars} onclick={typePaste}
								>Typen in VM</button
							>
						</div>
					</div>
				{/if}
			</div>
			<button class="bar-btn" onclick={toggleFullscreen} disabled={status !== 'connected'}>
				{fullscreen ? 'Venster' : 'Volledig scherm'}
			</button>
		</div>
	</div>

	{#if vm.console.enabled && !vm.console.local_only}
		<div class="exposed" role="alert">
			<strong>VNC is bereikbaar vanaf het netwerk.</strong> Deze VM luistert op alle adressen
			(0.0.0.0), niet alleen op 127.0.0.1.
			{#if isOff}
				<button class="btn small" disabled={toggling} onclick={enableConsole}>Beperken tot 127.0.0.1</button>
			{:else}
				Zet de VM uit om dit te beperken.
			{/if}
		</div>
	{/if}

	{#if keymapMissing}
		<div class="keymap-note" role="status">
			De toets <kbd>&lt; &gt;</kbd> werkt pas met de toetsentabel van VM Manager in de .vmx.
			{#if isOff}
				<button class="btn small" disabled={toggling} onclick={updateKeymap}>Toetsentabel instellen</button>
			{:else}
				Dat gebeurt vanzelf bij de volgende start via VM Manager.
			{/if}
		</div>
	{/if}

	{#if guestNote}
		<div class="keymap-note" class:error={guestNote.error} role="status">
			<span>{guestNote.text}</span>
			<button class="note-close" type="button" aria-label="Melding sluiten" onclick={() => (guestNote = null)}
				>×</button
			>
		</div>
	{/if}

	<div
		class="screen-wrap"
		bind:this={wrapEl}
		style:height={!fullscreen && !fill && fitHeight ? `${fitHeight}px` : undefined}
	>
		<!-- noVNC tekent hierin; focusin/focusout volgen of het toetsenbord naar de VM gaat -->
		<div
			class="screen"
			class:hidden={!canConnect}
			role="application"
			aria-label="Scherm van {vm.name}"
			bind:this={screenEl}
			onpointerleave={onPointerLeave}
			onfocusin={() => (keyboardInVm = true)}
			onfocusout={() => (keyboardInVm = false)}
		></div>

		{#if !vm.console.enabled}
			<div class="overlay">
				{#if vm.encrypted}
					<p>Versleutelde VM: de app kan VNC hier niet inschakelen.</p>
					<p class="small">VMware: VM Settings → Options → VNC Connections (en kies een wachtwoord).</p>
				{:else if isOff}
					<p>De console gebruikt de ingebouwde VNC-server van VMware.</p>
					<p class="small">Geen VMware Tools nodig, en geen Ctrl+Alt om de muis vrij te krijgen.</p>
					<button class="btn primary" disabled={toggling || busy} onclick={enableConsole}
						>Console inschakelen</button
					>
				{:else}
					<p>VNC staat uit voor deze VM.</p>
					<p class="small">Zet de VM uit om de console in te schakelen (de .vmx wordt dan aangepast).</p>
				{/if}
				{#if !isOff || vm.encrypted}
					<button class="btn" disabled={busy} onclick={() => onAction(startInVmware)}
						>{isOff ? 'Starten in VMware' : 'Open in VMware'}</button
					>
				{/if}
			</div>
		{:else if !running}
			<div class="overlay">
				<p>{isOff ? 'De VM staat uit.' : 'De VM is gesuspend.'}</p>
				<button class="btn primary" disabled={busy} onclick={() => onAction(isOff ? startButton : actionsFor(vm.power_state)[0])}
					>{isOff ? 'Starten' : 'Hervatten'}</button
				>
				{#if isOff}
					<button class="link" disabled={toggling} onclick={disableConsole}>Console uitschakelen</button>
				{/if}
			</div>
		{:else if status !== 'connected'}
			<div class="overlay" aria-live="polite">
				{#if needPassword}
					<form class="pw" onsubmit={sendPassword}>
						<label for="vnc-pw-{vm.id}">VNC-wachtwoord</label>
						<input id="vnc-pw-{vm.id}" type="password" autocomplete="off" bind:value={passwordInput} />
						<button class="btn primary small" type="submit">Verbinden</button>
					</form>
				{:else if status === 'connecting' || status === 'idle'}
					<p>Verbinden met de console…</p>
				{:else}
					<p>{statusMsg ?? 'Niet verbonden.'}</p>
					<button class="btn" onclick={() => attempt++}>Opnieuw verbinden</button>
				{/if}
			</div>
		{/if}
	</div>

	{#if toggleError}
		<div class="console-error" role="alert">{toggleError}</div>
	{/if}

	<div class="console-foot" bind:this={footEl}>
		{#if status === 'connected'}
			<span class="kbd-state" class:active={keyboardInVm}>
				{keyboardInVm
					? 'Toetsenbord → VM (klik buiten de console om los te laten)'
					: 'Klik in de console om te typen'}
			</span>
		{:else if vm.console.enabled}
			<span>VNC op poort {vm.console.port ?? '?'}{vm.console.local_only ? ' (alleen 127.0.0.1)' : ''}</span>
		{/if}
		<span class="foot-right">{@render foot?.()}</span>
	</div>
</section>

<style>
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
	.console.fill {
		height: 100%;
		flex: 1 1 auto;
	}
	.fill .screen-wrap {
		flex: 1;
		height: auto;
		min-height: 0;
	}
	/* Smalle tegel: minder tekst in de balk. */
	.fill .console-bar {
		gap: 8px;
		padding: 6px 8px;
	}
	.fill .toggle {
		display: none;
	}
	.console.fullscreen {
		border-radius: 0;
		border: 0;
	}
	.console-bar,
	.console-foot {
		padding: 8px 12px;
		background: var(--console-bar);
		color: #d1d5db;
		font-size: 13px;
		display: flex;
		align-items: center;
		gap: 12px;
		flex-wrap: wrap;
	}
	.console-foot {
		font-size: 12px;
		color: #9ca3af;
	}
	.foot-right {
		margin-left: auto;
		min-width: 0;
		display: flex;
		flex: 1;
		justify-content: flex-end;
	}
	.scale {
		display: inline-flex;
		border: 1px solid #374151;
		border-radius: var(--radius);
		overflow: hidden;
	}
	.seg,
	.bar-btn {
		height: 30px;
		padding: 0 10px;
		background: transparent;
		color: #e5e7eb;
		border: 0;
		font: inherit;
		font-size: 13px;
		cursor: pointer;
	}
	.seg + .seg {
		border-left: 1px solid #374151;
	}
	.seg[aria-pressed='true'] {
		background: var(--accent-bg);
		color: #fff;
		font-weight: 600;
	}
	.bar-btn {
		border: 1px solid #374151;
		border-radius: var(--radius);
	}
	.seg:hover:not(:disabled),
	.bar-btn:hover:not(:disabled) {
		background: #1f2937;
	}
	.seg[aria-pressed='true']:hover:not(:disabled) {
		background: var(--accent-bg-hover);
	}
	.seg:disabled,
	.bar-btn:disabled {
		opacity: 0.5;
		cursor: not-allowed;
	}
	.seg:focus-visible,
	.bar-btn:focus-visible,
	.menu-item:focus-visible {
		outline: 2px solid #93c5fd;
		outline-offset: -2px;
	}
	.toggle {
		display: inline-flex;
		align-items: center;
		gap: 6px;
		cursor: pointer;
	}
	.toggle input {
		accent-color: var(--accent);
		width: 16px;
		height: 16px;
	}
	.bar-right {
		margin-left: auto;
		display: flex;
		flex-wrap: wrap;
		gap: 6px;
	}
	.keys {
		position: relative;
	}
	.menu {
		position: absolute;
		right: 0;
		top: calc(100% + 4px);
		z-index: 10;
		min-width: 240px;
		background: var(--surface);
		color: var(--text);
		border: 1px solid var(--border);
		border-radius: var(--radius);
		box-shadow: 0 10px 30px rgb(0 0 0 / 0.25);
		padding: 4px;
		display: flex;
		flex-direction: column;
	}
	.menu-group {
		font-size: 11px;
		font-weight: 600;
		text-transform: uppercase;
		letter-spacing: 0.04em;
		color: var(--subtle);
		padding: 8px 8px 4px;
	}
	.menu-item {
		display: flex;
		justify-content: space-between;
		gap: 12px;
		background: none;
		border: 0;
		border-radius: 6px;
		padding: 7px 8px;
		font: inherit;
		font-size: 13px;
		text-align: left;
		cursor: pointer;
		color: var(--text);
	}
	.menu-item:hover {
		background: var(--accent-soft);
	}
	.layout-row .seg {
		height: 24px;
		padding: 0 10px;
		color: var(--text);
		border: 1px solid var(--border);
		border-radius: 6px;
		font-size: 12px;
	}
	.layout-row .seg:hover:not(:disabled) {
		background: var(--surface-2);
	}
	.layout-row .seg[aria-pressed='true'] {
		color: var(--on-accent);
		border-color: var(--accent-bg);
	}
	.keymap-note.error {
		background: var(--error-bg);
		color: var(--error-fg);
	}
	.note-close {
		margin-left: auto;
		background: none;
		border: 0;
		color: inherit;
		font-size: 16px;
		line-height: 1;
		cursor: pointer;
		padding: 0 4px;
	}
	.guest-menu {
		width: 380px;
		max-height: 70vh;
		overflow-y: auto;
	}
	.paste-menu {
		width: 380px;
		max-width: calc(100vw - 32px);
		padding: 8px;
		gap: 6px;
	}
	.paste-label {
		font-size: 12px;
		color: var(--muted);
		padding: 0 2px;
	}
	.paste-text {
		width: 100%;
		box-sizing: border-box;
		resize: vertical;
		font-family: var(--font-mono, 'JetBrains Mono', monospace);
		font-size: 12px;
		padding: 6px 8px;
		color: var(--text);
		background: var(--surface);
		border: 1px solid var(--border);
		border-radius: 6px;
	}
	.paste-count {
		margin-left: 8px;
		font-size: 12px;
	}
	.paste-warn {
		margin: 0;
		padding: 6px 8px;
		font-size: 12px;
		border-radius: 6px;
		background: var(--warning-bg);
		border: 1px solid var(--warning-border);
		color: var(--warning-fg);
	}
	.paste-actions {
		display: flex;
		justify-content: flex-end;
		gap: 6px;
	}
	.layout-row {
		display: flex;
		align-items: center;
		gap: 6px;
		padding: 6px 8px;
		font-size: 12px;
		color: var(--muted);
	}
	.layout-row span {
		margin-right: auto;
	}
	.menu-item.stacked {
		flex-direction: column;
		align-items: flex-start;
		gap: 3px;
	}
	.menu-cmd {
		font-family: var(--font-mono, 'JetBrains Mono', monospace);
		font-size: 11px;
		color: var(--text-2);
		background: var(--surface-2);
		border-radius: 4px;
		padding: 2px 5px;
		word-break: break-all;
	}
	.menu-hint {
		color: var(--muted);
		font-size: 12px;
	}
	.exposed {
		background: var(--error-bg);
		color: var(--error-fg);
		font-size: 13px;
		padding: 8px 12px;
		display: flex;
		gap: 8px;
		align-items: center;
		flex-wrap: wrap;
	}
	.screen-wrap {
		position: relative;
		height: 480px;
		background: var(--console-bg);
	}
	.fullscreen .screen-wrap {
		flex: 1;
		height: auto;
	}
	.screen {
		position: absolute;
		inset: 0;
	}
	.screen.hidden {
		visibility: hidden;
	}
	.overlay {
		position: absolute;
		inset: 0;
		background: #0f2a4a;
		color: #e5e7eb;
		display: flex;
		flex-direction: column;
		align-items: center;
		justify-content: center;
		gap: 10px;
		padding: 24px;
		text-align: center;
	}
	.overlay p {
		margin: 0;
	}
	.overlay .small {
		color: #cbd5e1;
		font-size: 13px;
	}
	.link {
		background: none;
		border: 0;
		color: #bfdbfe;
		text-decoration: underline;
		font: inherit;
		font-size: 13px;
		cursor: pointer;
	}
	.pw {
		display: flex;
		gap: 8px;
		align-items: center;
		flex-wrap: wrap;
		justify-content: center;
	}
	.pw input {
		height: 32px;
		border-radius: var(--radius);
		border: 1px solid var(--border-strong);
		padding: 0 8px;
		font: inherit;
	}
	.console-error {
		background: var(--error-bg);
		color: var(--danger);
		padding: 8px 12px;
		font-size: 13px;
	}
	.keymap-note {
		background: var(--info-bg);
		color: var(--info-fg);
		font-size: 13px;
		padding: 8px 12px;
		display: flex;
		gap: 8px;
		align-items: center;
		flex-wrap: wrap;
	}
	.keymap-note kbd {
		font-family: var(--mono);
		border: 1px solid var(--info-border);
		border-radius: 4px;
		padding: 0 4px;
		background: var(--surface);
	}
	.kbd-state.active {
		color: #93c5fd;
	}
</style>
