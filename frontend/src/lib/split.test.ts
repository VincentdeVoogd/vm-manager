import { describe, expect, it } from 'vitest';
import { addToSplit, canAdd, MAX_SPLIT, parseSplit, splitAreas } from './split';

describe('parseSplit', () => {
	it('alleen geldige id’s, zonder dubbels, max vier', () => {
		expect(parseSplit('A,B,A,../x,C,D,E')).toEqual(['A', 'B', 'C', 'D']);
		expect(parseSplit(null)).toEqual([]);
		expect(parseSplit('')).toEqual([]);
	});
});

describe('addToSplit', () => {
	it('voegt toe tot het maximum', () => {
		let ids = ['A'];
		for (const id of ['B', 'C', 'D', 'E']) ids = addToSplit(ids, id);
		expect(ids).toEqual(['A', 'B', 'C', 'D']);
		expect(ids).toHaveLength(MAX_SPLIT);
	});
	it('geen dubbels of rare id’s', () => {
		expect(addToSplit(['A'], 'A')).toEqual(['A']);
		expect(addToSplit(['A'], 'a/b')).toEqual(['A']);
	});
	it('canAdd zegt waarom niet', () => {
		expect(canAdd(['A'], 'A')).toBe('present');
		expect(canAdd(['A', 'B', 'C', 'D'], 'E')).toBe('full');
		expect(canAdd(['A'], 'B')).toBe('ok');
	});
});

describe('splitAreas', () => {
	it('2 naast elkaar, 3 met één grote, 4 als raster', () => {
		expect(splitAreas(2)).toMatchObject({ cols: 2, rows: 1 });
		expect(splitAreas(3).areas[0]).toBe('1 / 1 / 3 / 2'); // groot links
		expect(splitAreas(4).areas).toHaveLength(4);
		for (const n of [1, 2, 3, 4]) expect(splitAreas(n).areas).toHaveLength(n);
	});
});
