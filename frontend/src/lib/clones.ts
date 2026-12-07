// Klonen: naam controleren en een standaardkeuze voorstellen (zonder DOM, dus testbaar).
// Dezelfde regels als de backend (CloneRequest in backend/app/models.py): de naam wordt
// ook een mapnaam, dus alleen wat Windows overal toelaat.

import type { Snapshot } from './types';

const FORBIDDEN = '<>:"/\\|?*';
const RESERVED = new Set([
	'con',
	'prn',
	'aux',
	'nul',
	...[1, 2, 3, 4, 5, 6, 7, 8, 9].flatMap((n) => [`com${n}`, `lpt${n}`])
]);

/** Foutmelding voor een kloonnaam, of null als hij goed is. */
export function cloneNameError(name: string, existingNames: string[]): string | null {
	if (name.length === 0) return 'Geef de kloon een naam.';
	if (name.length > 64) return 'Maximaal 64 tekens.';
	if (name !== name.trim()) return 'Geen spaties aan het begin of einde.';
	if (name.endsWith('.')) return 'Geen punt op het einde.';
	if ([...name].some((c) => FORBIDDEN.includes(c) || c < ' '))
		return `Deze tekens mogen niet: ${FORBIDDEN.split('').join(' ')}`;
	if (name.startsWith('-') || name.startsWith('.')) return "Mag niet met '-' of '.' beginnen.";
	if (RESERVED.has(name.split('.')[0].toLowerCase())) return 'Gereserveerde naam in Windows.';
	const lower = name.toLowerCase();
	if (existingNames.some((n) => n.toLowerCase() === lower))
		return 'Er bestaat al een VM met deze naam.';
	return null;
}

/** Voorgestelde naam: "<naam> kloon", "<naam> kloon 2", … (vrij en geldig). */
export function suggestCloneName(source: string, existingNames: string[]): string {
	const base = `${source} kloon`.slice(0, 58).trim();
	for (let i = 1; i < 100; i++) {
		const candidate = i === 1 ? base : `${base} ${i}`;
		if (!cloneNameError(candidate, existingNames)) return candidate;
	}
	return '';
}

/** Snapshot die standaard geselecteerd wordt: de huidige, anders de nieuwste bruikbare. */
export function defaultCloneSnapshot(snapshots: Snapshot[]): string | null {
	const usable = snapshots.filter((s) => s.actionable);
	const current = usable.find((s) => s.is_current);
	return (current ?? usable.at(-1))?.id ?? null;
}
