import { describe, expect, it } from 'vitest';
import {
	actionsFor,
	formatGb,
	formatMemory,
	groupVms,
	guestOsLabel,
	internetLabel,
	ipSourceText,
	netmaskToPrefix,
	sameNetworkVms,
	snifferText,
	subnetLabel,
	timeAgo,
	networkView,
	vmResourceUsage
} from './format';
import type { IpSource, Network, PowerState, VMSummary } from './types';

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

	it('toont alleen andere actieve VMs op hetzelfde netwerk, met IP', () => {
		const member = (
			vm_id: string,
			vm_name: string,
			{
				connected = true,
				adapter_index = 0,
				power_state = 'on' as PowerState,
				ip = null as string | null
			} = {}
		) => ({
			vm_id,
			vm_name,
			power_state,
			adapter_index,
			mac: null,
			connected,
			ip: { address: ip, source: (ip ? 'dhcp_lease' : 'unknown') as IpSource, detail: null }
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
					member('A', 'pfSense', { adapter_index: 1, ip: '10.0.0.1' }),
					member('B', 'Kali'),
					member('C', 'Los', { connected: false }),
					member('D', 'Uit', { power_state: 'off', ip: '10.0.0.9' }),
					member('E', 'Pauze', { power_state: 'paused' })
				]
			}
		];
		const others = sameNetworkVms(nets, 'vmnet2', 'B');
		expect(others.map((o) => [o.vm_name, o.ip.address])).toEqual([
			['pfSense', '10.0.0.1'],
			['Pauze', null]
		]);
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

describe('IP-bron en sniffer', () => {
	const now = new Date('2026-12-07T12:00:00Z');

	it('toont hoe lang geleden een IP gezien werd', () => {
		expect(timeAgo('2026-12-07T11:59:40Z', now)).toBe('net nu');
		expect(timeAgo('2026-12-07T11:57:00Z', now)).toBe('3 min geleden');
		expect(timeAgo('2026-12-07T09:30:00Z', now)).toBe('2 u geleden');
		expect(timeAgo('kapot', now)).toBe('');
		const ip = { address: '192.168.3.1', source: 'seen', detail: null } as const;
		expect(ipSourceText({ ...ip, seen_at: '2026-12-07T11:55:00Z' }, now)).toBe(
			'gezien op het netwerk · 5 min geleden'
		);
		expect(ipSourceText({ ...ip, source: 'tools' }, now)).toBe('via VMware Tools');
	});

	it('beschrijft de toestand van de service', () => {
		expect(snifferText(null)).toBeNull();
		expect(
			snifferText({
				state: 'running',
				detail: null,
				active: true,
				networks: ['vmnet3', 'vmnet11'],
				sightings: 1
			})
		).toBe('IP-sniffer actief op VMnet3, VMnet11 · 1 waarneming');
		expect(
			snifferText({ state: 'error', detail: 'kapot', active: false, networks: [], sightings: 0 })
		).toBe('IP-sniffer: kapot');
		expect(
			snifferText({
				state: 'not_installed',
				detail: null,
				active: false,
				networks: [],
				sightings: 0
			})
		).toContain('niet geïnstalleerd');
		expect(
			snifferText({ state: 'running', detail: null, active: false, networks: [], sightings: 3 })
		).toBe('IP-sniffer wacht: geen VM aan');
	});
});

describe('vmResourceUsage', () => {
	const vmOf = (
		power_state: VMSummary['power_state'],
		cpus: number | null,
		memory_mb: number | null
	) =>
		({
			id: power_state,
			name: 'x',
			power_state,
			guest_os: null,
			cpus,
			memory_mb,
			encrypted: false,
			is_template: false
		}) as VMSummary;

	it('telt alleen draaiende en gepauzeerde VMs', () => {
		const usage = vmResourceUsage([
			vmOf('on', 4, 2048),
			vmOf('paused', 2, 1024),
			vmOf('suspended', 8, 8192),
			vmOf('off', 1, 512)
		]);
		expect(usage).toEqual({ count: 2, cpus: 6, memoryMb: 3072 });
	});

	it('onbekende waarden tellen als 0', () => {
		expect(vmResourceUsage([vmOf('on', null, null)])).toEqual({ count: 1, cpus: 0, memoryMb: 0 });
	});

	it('formatGb', () => {
		expect(formatGb(2048)).toBe('2 GB');
		expect(formatGb(32304)).toBe('31,5 GB');
	});
});

describe('networkView', () => {
	const member = (vm_id: string, power_state: PowerState, connected = true) => ({
		vm_id,
		vm_name: vm_id,
		power_state,
		adapter_index: 0,
		mac: null,
		connected,
		ip: { address: null, source: 'unknown' as const, detail: null }
	});
	const net = (id: string, vms: ReturnType<typeof member>[]): Network => ({
		id,
		name: id,
		type: 'nat',
		subnet: null,
		netmask: null,
		gateway: null,
		dhcp: false,
		label: null,
		internet: true,
		warning: null,
		vms
	});
	const nets = [
		net('vmnet8', [member('aan', 'on'), member('uit', 'off'), member('los', 'on', false)]),
		net('vmnet3', [member('pauze', 'paused')]),
		net('vmnet1', [member('uit2', 'off')])
	];

	it('alleen actief: draaiende, verbonden VMs en alleen netwerken waar die op zitten', () => {
		const view = networkView(nets, { onlyActive: true, showDisconnected: true });
		expect(view.map((r) => r.network.id)).toEqual(['vmnet8', 'vmnet3']);
		expect(view[0].vms.map((m) => m.vm_id)).toEqual(['aan']);
		expect(view[0].hidden).toBe(2);
	});

	it('standaard: alle netwerken, niet-verbonden adapters verborgen', () => {
		const view = networkView(nets, { onlyActive: false, showDisconnected: false });
		expect(view).toHaveLength(3);
		expect(view[0].vms.map((m) => m.vm_id)).toEqual(['aan', 'uit']);
	});
});
