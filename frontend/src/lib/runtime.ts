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

let current: Runtime = {
	base: '',
	token: import.meta.env.VITE_API_TOKEN ?? '',
	desktop: false
};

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

/** Eén keer bij het opstarten aanroepen, vóór het eerste API-verzoek. */
export async function initRuntime(): Promise<Runtime> {
	if (isDesktop()) {
		const { invoke } = await import('@tauri-apps/api/core');
		current = desktopRuntime(await invoke<BackendInfo>('backend_info'));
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
