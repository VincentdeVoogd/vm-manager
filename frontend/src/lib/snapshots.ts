// Snapshots als boom tonen (zonder DOM, dus testbaar).

import type { Snapshot } from './types';

export interface SnapshotRow {
	snapshot: Snapshot;
	depth: number;
	childCount: number;
}

const byCreated = (a: Snapshot, b: Snapshot) =>
	(a.created ?? '').localeCompare(b.created ?? '') || Number(a.id) - Number(b.id);

/** Diepte-eerst: elke snapshot gevolgd door zijn kinderen (oudste eerst), met inspringing.
 *  Een snapshot met een onbekende ouder komt als wortel bovenaan zijn tak. */
export function snapshotRows(snapshots: Snapshot[]): SnapshotRow[] {
	const ids = new Set(snapshots.map((s) => s.id));
	const children = new Map<string | null, Snapshot[]>();
	for (const s of snapshots) {
		const parent = s.parent_id && ids.has(s.parent_id) ? s.parent_id : null;
		children.set(parent, [...(children.get(parent) ?? []), s]);
	}
	const rows: SnapshotRow[] = [];
	const seen = new Set<string>();
	const walk = (parent: string | null, depth: number) => {
		for (const s of [...(children.get(parent) ?? [])].sort(byCreated)) {
			if (seen.has(s.id)) continue; // bescherming tegen een kringverwijzing
			seen.add(s.id);
			rows.push({ snapshot: s, depth, childCount: children.get(s.id)?.length ?? 0 });
			walk(s.id, depth + 1);
		}
	};
	walk(null, 0);
	return rows;
}

const DATE_FMT = new Intl.DateTimeFormat('nl-BE', {
	day: 'numeric',
	month: 'short',
	year: 'numeric',
	hour: '2-digit',
	minute: '2-digit'
});

export function formatSnapshotDate(iso: string | null): string {
	if (!iso) return 'datum onbekend';
	const d = new Date(iso);
	return Number.isNaN(d.getTime()) ? 'datum onbekend' : DATE_FMT.format(d);
}

/** Dezelfde regels als de backend, zodat de gebruiker meteen feedback krijgt. */
export function snapshotNameError(name: string, existing: Snapshot[]): string | null {
	if (!name.trim()) return 'Geef een naam.';
	if (name !== name.trim()) return 'Geen spaties aan het begin of einde.';
	if (name.length > 80) return 'Maximaal 80 tekens.';
	if (/[/\\"]/.test(name)) return 'De tekens / \\ en " mogen niet.';
	if (name.startsWith('-')) return "Mag niet met '-' beginnen.";
	if (existing.some((s) => s.name === name)) return 'Er bestaat al een snapshot met deze naam.';
	return null;
}
