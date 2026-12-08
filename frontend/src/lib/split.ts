// VM's naast elkaar (zonder DOM, dus testbaar).
//
// Welke VM's je naast elkaar ziet, staat in de URL (/machines/split?vms=A,B,C). Zo werkt
// vernieuwen, terug-knop en "Openen in browser" vanzelf.

/** Type voor slepen vanuit de zijbalk (eigen type: gewone tekst of links tellen niet). */
export const VM_DRAG_TYPE = 'application/x-vmm-vm';
export const MAX_SPLIT = 4;

const ID = /^[A-Za-z0-9]{1,64}$/;

/** ?vms=A,B → ['A', 'B']: alleen geldige id's, geen dubbels, hoogstens vier. */
export function parseSplit(param: string | null): string[] {
	const ids = (param ?? '').split(',').filter((id) => ID.test(id));
	return [...new Set(ids)].slice(0, MAX_SPLIT);
}

/** VM erbij. Staat hij er al, of zijn er al vier, dan verandert er niets. */
export function addToSplit(ids: string[], id: string): string[] {
	if (!ID.test(id) || ids.includes(id) || ids.length >= MAX_SPLIT) return ids;
	return [...ids, id];
}

export function canAdd(ids: string[], id: string): 'ok' | 'present' | 'full' {
	if (ids.includes(id)) return 'present';
	return ids.length >= MAX_SPLIT ? 'full' : 'ok';
}

/**
 * Indeling zoals "vensters vastzetten" in Windows:
 *   2 → links | rechts
 *   3 → groot links, twee boven elkaar rechts
 *   4 → 2 × 2
 * Geeft per tegel de CSS grid-area (rij-start / kolom-start / rij-eind / kolom-eind).
 */
export function splitAreas(n: number): {
	cols: number;
	rows: number;
	areas: string[];
} {
	switch (n) {
		case 0:
		case 1:
			return { cols: 1, rows: 1, areas: ['1 / 1 / 2 / 2'] };
		case 2:
			return { cols: 2, rows: 1, areas: ['1 / 1 / 2 / 2', '1 / 2 / 2 / 3'] };
		case 3:
			return {
				cols: 2,
				rows: 2,
				areas: ['1 / 1 / 3 / 2', '1 / 2 / 2 / 3', '2 / 2 / 3 / 3']
			};
		default:
			return {
				cols: 2,
				rows: 2,
				areas: ['1 / 1 / 2 / 2', '1 / 2 / 2 / 3', '2 / 1 / 3 / 2', '2 / 2 / 3 / 3']
			};
	}
}

/** Bestaat de sleep uit de zijbalk (en niet bv. een tekstselectie of bestand)? */
export function isVmDrag(e: DragEvent): boolean {
	return e.dataTransfer?.types.includes(VM_DRAG_TYPE) ?? false;
}
