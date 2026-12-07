// Gedeelde toestand: VM-lijst (zijbalk) en zoekterm (header).

import { api, ApiError } from './api';
import type { VMSummary } from './types';

class VmStore {
	vms = $state<VMSummary[]>([]);
	error = $state<string | null>(null);
	loaded = $state(false);

	async refresh(): Promise<void> {
		try {
			this.vms = await api.listVms();
			this.error = null;
		} catch (e) {
			this.error = e instanceof ApiError ? e.message : String(e);
		} finally {
			this.loaded = true;
		}
	}

	/** Na een actie: status van één VM meteen bijwerken, zonder hele lijst opnieuw te halen. */
	update(vm: VMSummary): void {
		this.vms = this.vms.map((v) => (v.id === vm.id ? vm : v));
	}
}

export const vmStore = new VmStore();

export const search = $state({ query: '' });
