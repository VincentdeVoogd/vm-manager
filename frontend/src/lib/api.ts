// Client voor de lokale backend. Elk /api-request draagt het API-token mee
// (zie backend/app/security.py): zonder token weigert de backend alles.

import { runtime } from './runtime';
import type {
	CloneRequest,
	ConsoleInfo,
	ConsoleSession,
	EventsSession,
	HostInfo,
	Network,
	PowerAction,
	SetupStatus,
	SnapshotList,
	VMDetail,
	VMSettings,
	VMSummary,
	TopologyLink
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
type Value = string | (() => string);

const UNREACHABLE = 'Backend niet bereikbaar. Draait hij op 127.0.0.1:8765?';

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
	if (response.status === 401)
		detail = import.meta.env.DEV
			? 'API-token ontbreekt of klopt niet (zie VITE_API_TOKEN)'
			: 'Geen toegang meer (VM Manager is herstart?). Open opnieuw via "Openen in browser" in de desktop-app.';
	if (response.status >= 500 && response.status !== 502 && detail.startsWith('Fout'))
		detail = UNREACHABLE;
	return new ApiError(response.status, code, detail);
}

/** Token en base mogen ook functies zijn: in de desktop-app zijn ze pas na het opstarten bekend. */
export function createApi(token: Value, fetchFn: FetchFn = fetch, base: Value = '/api') {
	const get = (v: Value) => (typeof v === 'function' ? v() : v);
	async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
		const headers = new Headers(init.headers);
		headers.set('Authorization', `Bearer ${get(token)}`);
		if (init.body) headers.set('Content-Type', 'application/json');
		let response: Response;
		try {
			response = await fetchFn(`${get(base)}${path}`, { ...init, headers });
		} catch {
			throw new ApiError(0, 'network', UNREACHABLE);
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
		getSettings: (id: string) => request<VMSettings>(`${vmPath(id)}/settings`),
		/** Wijzigt de .vmx (backend maakt eerst een backup); alleen als de VM uit staat. */
		updateSettings: (id: string, settings: VMSettings) =>
			request<VMDetail>(`${vmPath(id)}/settings`, {
				method: 'PUT',
				body: JSON.stringify(settings)
			}),
		/** Steekt de VMware Tools-cd in de draaiende VM (vmrun installTools). */
		mountTools: (id: string) => request<void>(`${vmPath(id)}/tools/mount`, { method: 'POST' }),
		deleteVm: (id: string) => request<void>(`${vmPath(id)}?confirm=true`, { method: 'DELETE' }),
		setTemplate: (id: string, template: boolean) =>
			request<VMDetail>(`${vmPath(id)}/template`, {
				method: 'PUT',
				body: JSON.stringify({ template, confirm: true })
			}),
		eventsSession: () => request<EventsSession>('/events/session', { method: 'POST' }),
		listNetworks: () => request<Network[]>('/networks'),
		listTopologyLinks: () => request<TopologyLink[]>('/topology/links'),
		addTopologyLink: (link: Omit<TopologyLink, 'id'>) =>
			request<TopologyLink>('/topology/links', { method: 'POST', body: JSON.stringify(link) }),
		deleteTopologyLink: (id: string) =>
			request<void>(`/topology/links/${encodeURIComponent(id)}`, { method: 'DELETE' }),
		getSetup: () => request<SetupStatus>('/setup'),
		/** Gegevens van 'vmrest -C'; de backend test ze en bewaart ze in Windows Credential Manager. */
		setVmrest: (user: string, password: string) =>
			request<SetupStatus>('/setup/vmrest', {
				method: 'PUT',
				body: JSON.stringify({ user, password })
			}),
		getHost: () => request<HostInfo>('/host'),
		/** Desktop-app: de backend opent de standaardbrowser met een eenmalige inlogcode. */
		openInBrowser: (path = '/') =>
			request<void>('/browser/open', { method: 'POST', body: JSON.stringify({ path }) })
	};
}

export type Api = ReturnType<typeof createApi>;

export const hasToken = () => Boolean(runtime().token);
export const api: Api = createApi(
	() => runtime().token,
	(...args) => fetch(...args),
	() => `${runtime().base}/api`
);
