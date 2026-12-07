// Client voor de lokale backend. Elk /api-request draagt het API-token mee
// (zie backend/app/security.py): zonder token weigert de backend alles.

import type {
	CloneRequest,
	ConsoleInfo,
	ConsoleSession,
	EventsSession,
	HostInfo,
	Network,
	PowerAction,
	SnapshotList,
	VMDetail,
	VMSummary
} from './types';

export class ApiError extends Error {
	constructor(
		public readonly status: number,
		public readonly code: string | null,
		message: string
	) {
		super(message);
		this.name = 'ApiError';
	}
}

type FetchFn = typeof fetch;

async function toError(response: Response): Promise<ApiError> {
	let detail = `Fout ${response.status}`;
	let code: string | null = null;
	try {
		const body = await response.json();
		if (typeof body?.detail === 'string') detail = body.detail;
		else if (Array.isArray(body?.detail)) detail = 'Ongeldige invoer';
		if (typeof body?.code === 'string') code = body.code;
	} catch {
		// geen JSON (bv. proxy-fout): standaardtekst houden
	}
	if (response.status === 401) detail = 'API-token ontbreekt of klopt niet (zie VITE_API_TOKEN)';
	if (response.status >= 500 && response.status !== 502 && detail.startsWith('Fout'))
		detail = 'Backend niet bereikbaar. Draait hij op 127.0.0.1:8765?';
	return new ApiError(response.status, code, detail);
}

export function createApi(token: string, fetchFn: FetchFn = fetch, base = '/api') {
	async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
		const headers = new Headers(init.headers);
		headers.set('Authorization', `Bearer ${token}`);
		if (init.body) headers.set('Content-Type', 'application/json');
		let response: Response;
		try {
			response = await fetchFn(`${base}${path}`, { ...init, headers });
		} catch {
			throw new ApiError(0, 'network', 'Backend niet bereikbaar. Draait hij op 127.0.0.1:8765?');
		}
		if (!response.ok) throw await toError(response);
		if (response.status === 204) return undefined as T; // geen inhoud (bv. na verwijderen)
		return (await response.json()) as T;
	}

	const vmPath = (id: string) => `/vms/${encodeURIComponent(id)}`;

	return {
		listVms: () => request<VMSummary[]>('/vms'),
		getVm: (id: string) => request<VMDetail>(vmPath(id)),
		power: (id: string, action: PowerAction, gui = false) =>
			request<VMSummary>(`${vmPath(id)}/power`, {
				method: 'POST',
				body: JSON.stringify({ action, gui })
			}),
		/** Wijzigt de .vmx (backend maakt eerst een backup); alleen als de VM uit staat. */
		enableConsole: (id: string) =>
			request<ConsoleInfo>(`${vmPath(id)}/console/enable`, {
				method: 'POST',
				body: JSON.stringify({ confirm: true })
			}),
		disableConsole: (id: string) =>
			request<ConsoleInfo>(`${vmPath(id)}/console/disable`, {
				method: 'POST',
				body: JSON.stringify({ confirm: true })
			}),
		consoleSession: (id: string) =>
			request<ConsoleSession>(`${vmPath(id)}/console/session`, {
				method: 'POST'
			}),
		listSnapshots: (id: string) => request<SnapshotList>(`${vmPath(id)}/snapshots`),
		createSnapshot: (id: string, name: string) =>
			request<SnapshotList>(`${vmPath(id)}/snapshots`, {
				method: 'POST',
				body: JSON.stringify({ name })
			}),
		revertSnapshot: (id: string, snapshotId: string) =>
			request<SnapshotList>(`${vmPath(id)}/snapshots/${encodeURIComponent(snapshotId)}/revert`, {
				method: 'POST',
				body: JSON.stringify({ confirm: true })
			}),
		deleteSnapshot: (id: string, snapshotId: string) =>
			request<SnapshotList>(`${vmPath(id)}/snapshots/${encodeURIComponent(snapshotId)}`, {
				method: 'DELETE'
			}),
		cloneVm: (id: string, body: CloneRequest) =>
			request<VMDetail>(`${vmPath(id)}/clone`, {
				method: 'POST',
				body: JSON.stringify(body)
			}),
		deleteVm: (id: string) => request<void>(`${vmPath(id)}?confirm=true`, { method: 'DELETE' }),
		setTemplate: (id: string, template: boolean) =>
			request<VMDetail>(`${vmPath(id)}/template`, {
				method: 'PUT',
				body: JSON.stringify({ template, confirm: true })
			}),
		eventsSession: () => request<EventsSession>('/events/session', { method: 'POST' }),
		listNetworks: () => request<Network[]>('/networks'),
		getHost: () => request<HostInfo>('/host')
	};
}

export type Api = ReturnType<typeof createApi>;

export const hasToken = Boolean(import.meta.env.VITE_API_TOKEN);
export const api: Api = createApi(import.meta.env.VITE_API_TOKEN ?? '');
