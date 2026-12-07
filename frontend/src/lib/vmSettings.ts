// Hulpfuncties voor de dialoog "Instellingen" (zonder DOM, dus testbaar).

import { NETWORK_STYLE } from './format';
import type { Network, VMSettings } from './types';

const GB = 1024;
const COMMON_MEMORY_MB = [512, ...[1, 2, 3, 4, 6, 8, 12, 16, 24, 32].map((gb) => gb * GB)];

/** Keuzes voor het geheugen: gangbare maten + de huidige waarde, oplopend. */
export function memoryOptions(current: number): number[] {
	return [...new Set([...COMMON_MEMORY_MB, current])].sort((a, b) => a - b);
}

export function memoryLabel(mb: number): string {
	return mb < GB ? `${mb} MB` : `${(mb / GB).toLocaleString('nl-BE', { maximumFractionDigits: 1 })} GB`;
}

export const CPU_OPTIONS = [1, 2, 3, 4, 6, 8, 12, 16];

export function cpuOptions(current: number): number[] {
	return [...new Set([...CPU_OPTIONS, current])].sort((a, b) => a - b);
}

/** Waarschuwingen (geen fouten: je mag het toch opslaan). */
export function settingsWarnings(s: VMSettings, hostTotalMb: number | null = null): string[] {
	const warnings: string[] = [];
	if (hostTotalMb && s.memory_mb > hostTotalMb * 0.75)
		warnings.push(
			`Meer dan 75% van het geheugen van deze pc (${memoryLabel(hostTotalMb)}): de pc kan traag worden.`
		);
	if (s.adapters.length === 0) warnings.push('Zonder netwerkadapter heeft de VM geen netwerk.');
	return warnings;
}

/** Fouten die opslaan tegenhouden. */
export function isoError(iso: string | null): string | null {
	if (iso === null || iso.trim() === '') return null;
	const value = iso.trim();
	if (!/^[A-Za-z]:\\|^\\\\/.test(value)) return 'Geef het volledige pad, bv. C:\\ISO\\kali.iso';
	if (!/\.iso$/i.test(value)) return 'Alleen .iso-bestanden';
	if (/["\r\n]/.test(value)) return 'Ongeldige tekens in het pad';
	return null;
}

export function isDirty(original: VMSettings, edited: VMSettings): boolean {
	const norm = (s: VMSettings) =>
		JSON.stringify({
			cpus: s.cpus,
			memory_mb: s.memory_mb,
			iso: s.iso_path?.trim() || null,
			adapters: s.adapters.map((a) => [a.index, a.network_id, a.connected_at_power_on])
		});
	return norm(original) !== norm(edited);
}

/** Tekst in de netwerkkeuze, bv. "VMnet11 · pfSense LAN (Intern)". */
export function networkOption(n: Pick<Network, 'name' | 'label' | 'type'>): string {
	return `${n.name}${n.label ? ` · ${n.label}` : ''} (${NETWORK_STYLE[n.type].label})`;
}

/** Netwerken waaraan je een adapter kunt hangen, in een logische volgorde. */
export function networkChoices(networks: Network[]): Network[] {
	const order = { bridged: 0, nat: 1, hostonly: 2, custom: 3, lansegment: 4 } as const;
	return [...networks].sort(
		(a, b) =>
			order[a.type] - order[b.type] ||
			a.name.localeCompare(b.name, 'nl', { numeric: true })
	);
}
