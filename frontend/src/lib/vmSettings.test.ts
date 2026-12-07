import { describe, expect, it } from 'vitest';
import type { Network, VMSettings } from './types';
import {
	cpuOptions,
	isDirty,
	isoError,
	memoryLabel,
	memoryOptions,
	networkChoices,
	networkOption,
	settingsWarnings
} from './vmSettings';

const base: VMSettings = {
	cpus: 2,
	memory_mb: 2048,
	adapters: [{ index: 0, network_id: 'vmnet8', connected_at_power_on: true }],
	iso_path: null,
	cd_available: true
};

describe('instellingen', () => {
	it('geheugen- en CPU-keuzes bevatten altijd de huidige waarde', () => {
		expect(memoryOptions(2048)).toContain(2048);
		expect(memoryOptions(5000)).toContain(5000);
		expect(memoryOptions(5000)).toEqual([...memoryOptions(5000)].sort((a, b) => a - b));
		expect(cpuOptions(5)).toEqual([1, 2, 3, 4, 5, 6, 8, 12, 16]);
		expect(memoryLabel(512)).toBe('512 MB');
		expect(memoryLabel(6144)).toBe('6 GB');
		expect(memoryLabel(1536)).toBe('1,5 GB');
	});

	it('waarschuwt bij veel geheugen of zonder netwerk', () => {
		expect(settingsWarnings(base, 32768)).toEqual([]);
		expect(settingsWarnings({ ...base, memory_mb: 28672 }, 32768)[0]).toContain('75%');
		expect(settingsWarnings({ ...base, adapters: [] })).toHaveLength(1);
	});

	it('controleert het ISO-pad', () => {
		expect(isoError(null)).toBeNull();
		expect(isoError('  ')).toBeNull();
		expect(isoError('C:\\ISO\\kali.iso')).toBeNull();
		expect(isoError('\\\\nas\\iso\\pfSense.ISO')).toBeNull();
		expect(isoError('kali.iso')).toContain('volledige pad');
		expect(isoError('C:\\ISO\\kali.img')).toContain('.iso');
	});

	it('ziet of er iets veranderd is', () => {
		expect(isDirty(base, { ...base })).toBe(false);
		expect(isDirty(base, { ...base, iso_path: '' })).toBe(false);
		expect(isDirty(base, { ...base, cpus: 4 })).toBe(true);
		expect(
			isDirty(base, {
				...base,
				adapters: [{ index: 0, network_id: 'vmnet8', connected_at_power_on: false }]
			})
		).toBe(true);
	});

	it('netwerkkeuze: leesbaar en in een logische volgorde', () => {
		const net = (id: string, type: Network['type'], label: string | null = null) =>
			({ id, name: id.replace('vmnet', 'VMnet'), type, label }) as Network;
		const sorted = networkChoices([
			net('vmnet11', 'custom'),
			net('vmnet2', 'custom'),
			net('vmnet8', 'nat'),
			net('vmnet0', 'bridged')
		]);
		expect(sorted.map((n) => n.id)).toEqual(['vmnet0', 'vmnet8', 'vmnet2', 'vmnet11']);
		expect(networkOption(net('vmnet11', 'custom', 'pfSense LAN'))).toBe(
			'VMnet11 · pfSense LAN (Intern)'
		);
	});
});
