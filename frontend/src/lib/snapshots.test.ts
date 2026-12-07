import { describe, expect, it } from 'vitest';
import { formatSnapshotDate, snapshotNameError, snapshotRows } from './snapshots';
import type { Snapshot } from './types';

function snap(id: string, parent: string | null, created: string, name = `s${id}`): Snapshot {
	return {
		id,
		name,
		description: null,
		created,
		parent_id: parent,
		is_current: false,
		actionable: true,
		with_memory: false,
		used_by_clones: []
	};
}

describe('snapshotRows', () => {
	it('toont de boom diepte-eerst, kinderen op datum', () => {
		const rows = snapshotRows([
			snap('1', null, '2026-11-01T10:00:00Z'),
			snap('3', '1', '2026-11-03T10:00:00Z'),
			snap('2', '1', '2026-11-02T10:00:00Z'),
			snap('4', '2', '2026-11-04T10:00:00Z')
		]);
		expect(rows.map((r) => `${'-'.repeat(r.depth)}${r.snapshot.id}`)).toEqual([
			'1',
			'-2',
			'--4',
			'-3'
		]);
		expect(rows[0].childCount).toBe(2);
	});

	it('maakt een wees een wortel en loopt niet vast op een kring', () => {
		const rows = snapshotRows([
			snap('1', '99', '2026-11-01T10:00:00Z'),
			snap('2', '3', '2026-11-02T10:00:00Z'),
			snap('3', '2', '2026-11-03T10:00:00Z')
		]);
		expect(rows.map((r) => r.snapshot.id)).toEqual(['1']);
	});
});

describe('snapshotNameError', () => {
	const existing = [snap('1', null, '', 'basis')];
	it('volgt de regels van de backend', () => {
		expect(snapshotNameError('Voor aanval', existing)).toBeNull();
		expect(snapshotNameError('', existing)).not.toBeNull();
		expect(snapshotNameError(' a', existing)).not.toBeNull();
		expect(snapshotNameError('a/b', existing)).not.toBeNull();
		expect(snapshotNameError('-x', existing)).not.toBeNull();
		expect(snapshotNameError('x'.repeat(81), existing)).not.toBeNull();
		expect(snapshotNameError('basis', existing)).toMatch(/bestaat al/);
	});
});

describe('formatSnapshotDate', () => {
	it('geeft een leesbare datum of "onbekend"', () => {
		expect(formatSnapshotDate(null)).toBe('datum onbekend');
		expect(formatSnapshotDate('rommel')).toBe('datum onbekend');
		expect(formatSnapshotDate('2026-12-07T15:37:24Z')).toMatch(/2026/);
	});
});
