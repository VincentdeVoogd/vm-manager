import { describe, expect, it } from 'vitest';
import { buildCommands, filterCommands } from './palette';
import type { PowerState, VMSummary } from './types';

const vm = (id: string, name: string, power_state: PowerState): VMSummary => ({
	id,
	name,
	power_state,
	guest_os: 'otherlinux-64',
	cpus: 1,
	memory_mb: 1024,
	encrypted: false,
	is_template: false
});

const vms = [
	vm('K1', 'Kali - Attacker', 'on'),
	vm('W1', 'Windows 11 x64', 'off'),
	vm('P1', 'pfSense', 'suspended')
];
const commands = buildCommands(vms);
const labels = (q: string) => filterCommands(commands, q).map((c) => c.label);

describe('buildCommands', () => {
	it('maakt acties die passen bij de status', () => {
		const actions = commands.filter((c) => c.group === 'Acties').map((c) => c.label);
		expect(actions).toContain('Afsluiten: Kali - Attacker');
		expect(actions).toContain('Starten: Windows 11 x64');
		expect(actions).toContain('Hervatten: pfSense');
		expect(actions).not.toContain('Starten: Kali - Attacker');
	});

	it('forceer uit vraagt bevestiging', () => {
		const force = commands.find((c) => c.label === 'Forceer uit: Kali - Attacker');
		expect(force?.run).toMatchObject({ kind: 'power', action: 'poweroff' });
		expect(force?.run.kind === 'power' && force.run.confirm).toBeTruthy();
	});
});

describe('filterCommands', () => {
	it('zonder zoekterm: navigatie en VMs, geen acties', () => {
		const result = filterCommands(commands, '  ');
		expect(result.some((c) => c.group === 'Acties')).toBe(false);
		expect(result.map((c) => c.label)).toContain('Netwerkkaart');
		expect(result.map((c) => c.label)).toContain('pfSense');
	});

	it('alle woorden moeten passen, in willekeurige volgorde', () => {
		expect(labels('kali afsl')).toEqual(['Afsluiten: Kali - Attacker']);
		expect(labels('start win')).toEqual([
			'Starten: Windows 11 x64',
			'Starten in VMware: Windows 11 x64'
		]);
	});

	it("VM's eerst, en wat met de zoekterm begint bovenaan", () => {
		const result = labels('kali');
		expect(result[0]).toBe('Kali - Attacker');
		expect(result.slice(1).every((l) => l.includes(': Kali'))).toBe(true);
	});

	it('zoekt in zoekwoorden en negeert hoofdletters/accenten', () => {
		expect(labels('NAT')).toEqual(['Netwerkkaart']);
		expect(labels('pféSense')).toEqual([]);
		expect(labels('PFSENSE')[0]).toBe('pfSense');
	});

	it('accenten in de naam tellen niet', () => {
		const cmds = buildCommands([vm('C1', 'Café-server', 'off')]);
		expect(filterCommands(cmds, 'cafe')[0].label).toBe('Café-server');
	});

	it('niets gevonden', () => {
		expect(labels('bestaatniet')).toEqual([]);
	});
});
