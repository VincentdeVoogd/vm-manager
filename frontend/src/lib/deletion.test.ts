import { describe, expect, it } from 'vitest';
import { canDelete, deleteConditions } from './deletion';
import type { VMDetail } from './types';

const vm = (over: Partial<VMDetail> = {}): VMDetail => ({
	id: 'X',
	name: 'Kali test',
	power_state: 'off',
	guest_os: null,
	cpus: 1,
	memory_mb: 1024,
	encrypted: false,
	is_template: false,
	path: 'C:\\VMs\\Kali test\\Kali test.vmx',
	tools_running: null,
	adapters: [],
	console: { enabled: false, port: null, local_only: false, password_known: false, physical_keymap: false },
	linked_clone_of: null,
	linked_clones: [],
	...over
});

describe('deleteConditions', () => {
	it('alles in orde bij een uitgeschakelde, gewone VM', () => {
		expect(deleteConditions(vm()).every((c) => c.ok)).toBe(true);
	});

	it.each([
		[{ power_state: 'on' as const }, 'staat uit'],
		[{ power_state: 'suspended' as const }, 'staat uit'],
		[{ is_template: true }, 'Template'],
		[{ encrypted: true }, 'versleuteld'],
		[{ linked_clones: ['Kloon 1', 'Kloon 2'] }, 'klonen']
	])('%o blokkeert "%s"', (over, label) => {
		const failed = deleteConditions(vm(over)).filter((c) => !c.ok);
		expect(failed).toHaveLength(1);
		expect(failed[0].label).toContain(label);
	});

	it('zegt welke klonen eerst weg moeten', () => {
		const c = deleteConditions(vm({ linked_clones: ['A', 'B'] })).find((c) => !c.ok);
		expect(c?.fix).toBe('Verwijder eerst: A, B.');
	});
});

describe('canDelete', () => {
	it('vraagt exact de naam', () => {
		expect(canDelete(vm(), 'Kali test')).toBe(true);
		expect(canDelete(vm(), 'kali test')).toBe(false);
		expect(canDelete(vm(), '')).toBe(false);
	});

	it('nooit als een voorwaarde faalt, ook niet met de juiste naam', () => {
		expect(canDelete(vm({ power_state: 'on' }), 'Kali test')).toBe(false);
	});
});
