import { describe, expect, it } from 'vitest';
import { cloneNameError, defaultCloneSnapshot, suggestCloneName } from './clones';
import type { Snapshot } from './types';

describe('cloneNameError', () => {
	it('aanvaardt gewone namen', () => {
		expect(cloneNameError('Kali kloon 2', [])).toBeNull();
		expect(cloneNameError('web-01_test.lab', [])).toBeNull();
	});

	it.each([
		'',
		' x',
		'x ',
		'x.',
		'..',
		'../x',
		'a\\b',
		'a/b',
		'a:b',
		'a*b',
		'-x',
		'.x',
		'CON',
		'com1.vm',
		'regel\neinde',
		'x'.repeat(65)
	])('weigert %j', (name) => {
		expect(cloneNameError(name, [])).not.toBeNull();
	});

	it('weigert een bestaande naam (hoofdletterongevoelig)', () => {
		expect(cloneNameError('KALI', ['kali'])).toMatch(/bestaat al/);
	});
});

describe('suggestCloneName', () => {
	it('neemt de eerste vrije naam', () => {
		expect(suggestCloneName('Kali', [])).toBe('Kali kloon');
		expect(suggestCloneName('Kali', ['Kali kloon', 'kali kloon 2'])).toBe('Kali kloon 3');
	});

	it('maakt een ongeldige bronnaam niet erger', () => {
		expect(cloneNameError(suggestCloneName('x'.repeat(80), []), [])).toBeNull();
	});
});

describe('defaultCloneSnapshot', () => {
	const snap = (id: string, is_current = false, actionable = true): Snapshot => ({
		id,
		name: `s${id}`,
		description: null,
		created: null,
		parent_id: null,
		is_current,
		actionable,
		with_memory: false,
		used_by_clones: []
	});

	it('kiest de huidige, anders de laatste bruikbare', () => {
		expect(defaultCloneSnapshot([snap('1'), snap('2', true), snap('3')])).toBe('2');
		expect(defaultCloneSnapshot([snap('1'), snap('2'), snap('3', false, false)])).toBe('2');
		expect(defaultCloneSnapshot([snap('1', true, false)])).toBeNull();
		expect(defaultCloneSnapshot([])).toBeNull();
	});
});
