// Live status: één WebSocket naar de backend, die de VM-lijst stuurt als er iets verandert
// (ook wijzigingen buiten de app, bv. in Workstation). Valt de verbinding weg, dan opnieuw
// proberen met oplopende wachttijd.

import { api } from './api';
import { wsUrl } from './console';
import { backendLocation, runtime } from './runtime';
import { vmStore } from './state.svelte';
import type { StatusEvent } from './types';

export type LiveState = 'connecting' | 'live' | 'offline';

/** Wachttijd vóór de volgende poging: 1, 2, 4, 8 s en dan telkens 15 s. */
export function reconnectDelay(attempt: number): number {
	return Math.min(1000 * 2 ** attempt, 15000);
}

class LiveStatus {
	state = $state<LiveState>('connecting');
	#ws: WebSocket | null = null;
	#attempt = 0;
	#timer: ReturnType<typeof setTimeout> | undefined;
	#running = false;

	start(): void {
		if (this.#running) return;
		this.#running = true;
		this.#connect();
	}

	stop(): void {
		this.#running = false;
		clearTimeout(this.#timer);
		const ws = this.#ws;
		this.#ws = null;
		ws?.close();
	}

	async #connect(): Promise<void> {
		this.state = 'connecting';
		let path: string;
		try {
			path = (await api.eventsSession()).ws_path; // eenmalig ticket, met API-token
		} catch {
			this.#retry();
			return;
		}
		if (!this.#running) return;
		const ws = new WebSocket(wsUrl(path, backendLocation(runtime(), location)));
		this.#ws = ws;
		ws.onopen = () => {
			this.#attempt = 0;
			this.state = 'live';
		};
		ws.onmessage = (e: MessageEvent<string>) => {
			vmStore.applyLive(JSON.parse(e.data) as StatusEvent);
		};
		ws.onclose = () => {
			if (this.#ws !== ws) return; // bewust gesloten (stop)
			this.#ws = null;
			this.#retry();
		};
	}

	#retry(): void {
		if (!this.#running) return;
		this.state = 'offline';
		this.#timer = setTimeout(() => this.#connect(), reconnectDelay(this.#attempt++));
	}
}

export const liveStatus = new LiveStatus();
