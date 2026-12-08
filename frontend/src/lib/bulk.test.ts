import { describe, expect, it } from 'vitest';
import { bulkTargets, runBulk } from './bulk';
import type { PowerState, VMSummary } from './types';

const vm = (name: string, power_state: PowerState) =>
	({ id: name.toUpperCase(), name, power_state }) as VMSummary;

const VMS = [vm('a', 'on'), vm('b', 'paused'), vm('c', 'suspended'), vm('d', 'off')];

describe('bulkTargets', () => {
	it('netjes afsluiten: alleen VMs die aan staan', () => {
		expect(bulkTargets(VMS, 'shutdown').map((v) => v.name)).toEqual(['a']);
	});
	it('forceer uit: ook gepauzeerd, niet gesuspend of uit', () => {
		expect(bulkTargets(VMS, 'poweroff').map((v) => v.name)).toEqual(['a', 'b']);
	});
});

describe('runBulk', () => {
	it('gaat door na een fout en meldt per VM', async () => {
		const calls: string[] = [];
		const result = await runBulk([vm('a', 'on'), vm('b', 'on')], 'shutdown', async (id) => {
			calls.push(id);
			if (id === 'B') throw new Error('Geen VMware Tools');
		});
		expect(calls).toEqual(['A', 'B']);
		expect(result).toEqual({
			ok: ['a'],
			failed: [{ name: 'b', message: 'Geen VMware Tools' }]
		});
	});
});
