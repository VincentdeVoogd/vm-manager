// Alle draaiende VM's in één keer uitschakelen (zonder DOM, dus testbaar).

import type { PowerAction, VMSummary } from './types';

export type BulkAction = Extract<PowerAction, 'shutdown' | 'poweroff'>;

/**
 * Welke VM's doen mee? Netjes afsluiten kan alleen als de VM aan staat (en vraagt VMware
 * Tools in de gast). Forceer uit ook voor gepauzeerde VM's. Gesuspende VM's laten we met rust:
 * die draaien niet en hun opgeslagen toestand zou verloren gaan.
 */
export function bulkTargets(vms: VMSummary[], action: BulkAction): VMSummary[] {
	const states = action === 'shutdown' ? ['on'] : ['on', 'paused'];
	return vms.filter((v) => states.includes(v.power_state));
}

export interface BulkResult {
	ok: string[];
	failed: { name: string; message: string }[];
}

/** Alles tegelijk; één fout houdt de rest niet tegen. */
export async function runBulk(
	vms: VMSummary[],
	action: BulkAction,
	power: (id: string, action: BulkAction) => Promise<unknown>
): Promise<BulkResult> {
	const results = await Promise.allSettled(vms.map((v) => power(v.id, action)));
	const out: BulkResult = { ok: [], failed: [] };
	results.forEach((r, i) => {
		if (r.status === 'fulfilled') out.ok.push(vms[i].name);
		else
			out.failed.push({
				name: vms[i].name,
				message: r.reason instanceof Error ? r.reason.message : String(r.reason)
			});
	});
	return out;
}
