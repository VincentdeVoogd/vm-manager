import { describe, expect, it } from 'vitest';
import {
	actionsFor,
	formatMemory,
	groupVms,
	guestOsLabel,
	internetLabel,
	netmaskToPrefix,
	sameNetworkVms,
	subnetLabel
} from './format';
import type { Network, PowerState, VMSummary } from './types';

const vm = (name: string, power_state: PowerState): VMSummary => ({
	id: name.toUpperCase().replace(/\W/g, ''),
	name,
	power_state,
	guest_os: null,
	cpus: 1,
	memory_mb: 1024,
	encrypted: false,
	is_template: false
});

describe('actionsFor', () => {
	it('geeft per toestand alleen zinvolle acties (zelfde regels als de backend)', () => {
		const names = (s: PowerState) => actionsFor(s).map((a) => a.action);
		expect(names('off')).toEqual(['start', 'start']);
		expect(actionsFor('off')[1].gui).toBe(true);
		expect(names('on')).toEqual(['pause', 'suspend', 'shutdown', 'poweroff']);
		expect(names('paused')).toEqual(['resume', 'poweroff']);
		expect(names('suspended')).toEqual(['start', 'poweroff']);
	});

	it('vraagt bevestiging bij forceer uit', () => {
		const force = actionsFor('on').find((a) => a.action === 'poweroff');
		expect(force?.confirm).toBeTruthy();
		expect(force?.variant).toBe('danger');
	});
});

describe('groupVms', () => {
	const vms = [vm('Kali', 'off'), vm('pfSense', 'on'), vm('Wazuh', 'suspended'), vm('Eve', 'off')];

	it('zet draaiende VMs bovenaan, alfabetisch', () => {
		const groups = groupVms(vms);
		expect(groups.map((g) => g.title)).toEqual(['Actief', 'Uit']);
		expect(groups[0].vms.map((v) => v.name)).toEqual(['pfSense', 'Wazuh']);
		expect(groups[1].vms.map((v) => v.name)).toEqual(['Eve', 'Kali']);
	});

	it('filtert op zoekterm en laat lege groepen weg', () => {
		expect(groupVms(vms, ' KAL ')).toEqual([{ title: 'Uit', vms: [vms[0]] }]);
		expect(groupVms(vms, 'bestaat-niet')).toEqual([]);
	});
});

describe('netwerk', () => {
	it('rekent een netmasker om naar een prefix', () => {
		expect(netmaskToPrefix('255.255.255.0')).toBe(24);
		expect(netmaskToPrefix('255.255.0.0')).toBe(16);
		expect(netmaskToPrefix('255.255.255.255')).toBe(32);
		expect(netmaskToPrefix('255.0.255.0')).toBeNull();
		expect(netmaskToPrefix('kapot')).toBeNull();
	});

	it('toont subnet in CIDR-notatie', () => {
		expect(subnetLabel({ type: 'nat', subnet: '192.168.92.0', netmask: '255.255.255.0' })).toBe(
			'192.168.92.0/24'
		);
		expect(subnetLabel({ type: 'custom', subnet: null, netmask: null })).toBe('subnet onbekend');
		expect(subnetLabel({ type: 'bridged', subnet: null, netmask: null })).toBe(
			'zelfde als thuisnetwerk'
		);
	});

	it('beschrijft internettoegang', () => {
		expect(internetLabel({ type: 'nat', internet: true }).text).toContain('ja');
		expect(internetLabel({ type: 'custom', internet: false }).text).toContain('nee');
		expect(internetLabel({ type: 'bridged', internet: true }).text).toContain('LAN');
	});

	it('vindt andere verbonden VMs op hetzelfde netwerk', () => {
		const member = (vm_id: string, vm_name: string, connected = true, adapter_index = 0) => ({
			vm_id,
			vm_name,
			power_state: 'off' as const,
			adapter_index,
			mac: null,
			connected,
			ip: { address: null, source: 'unknown' as const, detail: null }
		});
		const nets: Network[] = [
			{
				id: 'vmnet2',
				name: 'VMnet2',
				label: null,
				type: 'custom',
				subnet: null,
				netmask: null,
				gateway: null,
				dhcp: false,
				internet: false,
				warning: null,
				vms: [
					member('A', 'pfSense'),
					member('A', 'pfSense', true, 1),
					member('B', 'Kali'),
					member('C', 'Los', false)
				]
			}
		];
		expect(sameNetworkVms(nets, 'vmnet2', 'B')).toEqual(['pfSense']);
		expect(sameNetworkVms(nets, 'vmnet9', 'B')).toEqual([]);
	});
});

describe('VM-weergave', () => {
	it('maakt guest-OS en geheugen leesbaar', () => {
		expect(guestOsLabel('windows11-64')).toBe('Windows 11 (64-bit)');
		expect(guestOsLabel('freeBSD12-64')).toBe('FreeBSD 12 (64-bit)');
		expect(guestOsLabel('iets-raars')).toBe('iets-raars');
		expect(guestOsLabel(null)).toBe('Onbekend OS');
		expect(formatMemory(4096)).toBe('4 GB RAM');
		expect(formatMemory(6208)).toBe('6,1 GB RAM');
	});
});
