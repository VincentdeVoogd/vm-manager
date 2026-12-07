// Waar staat de backend, en met welk token?
//
// - In de browser (npm run dev): zelfde origin (Vite proxy't /api), token uit VITE_API_TOKEN.
// - In de desktop-app (Tauri): de app start de backend zelf op een vrije poort met een
//   willekeurig token, en geeft die via het Tauri-commando `backend_info` door. Het token
//   staat dus nergens op schijf en verandert bij elke start.

export interface Runtime {
	/** '' = zelfde origin als de pagina; anders bv. 'http://127.0.0.1:51234'. */
	base: string;
	token: string;
	desktop: boolean;
}

interface BackendInfo {
	port: number;
	token: string;
}

// VITE_API_TOKEN alleen in dev (npm run dev): in een productiebuild valt deze tak weg, zodat
// een token uit .env.local nooit in de gebouwde bestanden (en de installer) belandt.
const DEV_TOKEN: string = import.meta.env.DEV ? (import.meta.env.VITE_API_TOKEN ?? '') : '';

let current: Runtime = { base: '', token: DEV_TOKEN, desktop: false };

export function isDesktop(): boolean {
	return typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window;
}

/** Bouw de runtime uit het antwoord van `backend_info` (en valideer het: alleen loopback). */
export function desktopRuntime(info: BackendInfo): Runtime {
	if (!Number.isInteger(info.port) || info.port < 1024 || info.port > 65535)
		throw new Error(`Ongeldige backendpoort: ${info.port}`);
	if (typeof info.token !== 'string' || info.token.length < 16)
		throw new Error('Ongeldig backend-token');
	return { base: `http://127.0.0.1:${info.port}`, token: info.token, desktop: true };
}

// --- Openen in de webbrowser (vanuit de desktop-app) ---
// De desktop-app opent http://127.0.0.1:<poort>/#login=<code>. De code is eenmalig en 60 s
// geldig; hier ruilen we hem in voor het token. Het fragment (#...) gaat nooit naar een server.

export const TOKEN_KEY = 'vmm.token';
/** Hier zet het inline-script in app.html de code neer (en wist het de adresbalk). */
export const PENDING_LOGIN_KEY = 'vmm.login';
const LOGIN_HASH = /^#login=([A-Za-z0-9_-]{20,100})$/;
const LOGIN_CODE = /^[A-Za-z0-9_-]{20,100}$/;

export function loginCodeFromHash(hash: string): string | null {
	return LOGIN_HASH.exec(hash)?.[1] ?? null;
}

/** Code die app.html klaarzette (eenmalig: meteen weggehaald). */
export function takePendingLoginCode(
	storage: Pick<Storage, 'getItem' | 'removeItem'> | null
): string | null {
	const code = storage?.getItem(PENDING_LOGIN_KEY) ?? null;
	storage?.removeItem(PENDING_LOGIN_KEY);
	return code && LOGIN_CODE.test(code) ? code : null;
}

export async function exchangeLoginCode(
	code: string,
	fetchFn: typeof fetch = fetch
): Promise<string> {
	const response = await fetchFn('/auth/browser-login', {
		method: 'POST',
		headers: { 'Content-Type': 'application/json' },
		body: JSON.stringify({ code })
	});
	const body = await response.json().catch(() => null);
	if (!response.ok || typeof body?.token !== 'string')
		throw new Error(
			typeof body?.detail === 'string' ? body.detail : `Inloggen mislukt (${response.status})`
		);
	return body.token;
}

interface BrowserEnv {
	/** Verse login-code, al uit de adresbalk gehaald. */
	code: string | null;
	storage: Pick<Storage, 'getItem' | 'setItem'> | null;
	envToken: string;
	fetchFn?: typeof fetch;
}

/** Browser: token uit een verse login-code, anders uit VITE_API_TOKEN (dev), anders bewaard. */
export async function browserRuntime(env: BrowserEnv): Promise<Runtime> {
	let token = env.envToken;
	if (env.code) {
		token = await exchangeLoginCode(env.code, env.fetchFn);
		env.storage?.setItem(TOKEN_KEY, token);
	} else if (!token) {
		token = env.storage?.getItem(TOKEN_KEY) ?? '';
	}
	return { base: '', token, desktop: false };
}

function safeStorage(kind: 'localStorage' | 'sessionStorage'): Storage | null {
	try {
		return window[kind];
	} catch {
		return null;
	}
}

/** Eén keer bij het opstarten aanroepen, vóór het eerste API-verzoek. */
export async function initRuntime(): Promise<Runtime> {
	if (isDesktop()) {
		const { invoke } = await import('@tauri-apps/api/core');
		current = desktopRuntime(await invoke<BackendInfo>('backend_info'));
	} else {
		current = await browserRuntime({
			code: takePendingLoginCode(safeStorage('sessionStorage')),
			storage: safeStorage('localStorage'),
			envToken: DEV_TOKEN
		});
	}
	return current;
}

export function runtime(): Runtime {
	return current;
}

/** Protocol + host waar WebSockets naartoe moeten (backend, niet per se de pagina). */
export function backendLocation(
	rt: Runtime,
	loc: Pick<Location, 'protocol' | 'host'>
): Pick<Location, 'protocol' | 'host'> {
	if (!rt.base) return loc;
	const url = new URL(rt.base);
	return { protocol: url.protocol, host: url.host };
}
