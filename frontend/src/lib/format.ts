// Pure hulpfuncties voor weergave: makkelijk te testen, geen Svelte nodig.

import type {
	IpInfo,
	IpSnifferInfo,
	IpSource,
	Network,
	NetworkType,
	PowerAction,
	PowerState,
	VMSummary
} from './types';

// ---------- Power ----------

export const POWER_LABEL: Record<PowerState, string> = {
	on: 'Actief',
	off: 'Uit',
	suspended: 'Gesuspend',
	paused: 'Gepauzeerd',
	unknown: 'Onbekend'
};

/** Kleuren uit het ontwerp; tekstkleuren halen ≥ 4.5:1 op wit. */
export const POWER_COLOR: Record<PowerState, { dot: string; text: string }> = {
	on: { dot: '#16a34a', text: 'var(--st-on)' },
	paused: { dot: '#d97706', text: 'var(--st-paused)' },
	suspended: { dot: '#2563eb', text: 'var(--st-suspended)' },
	off: { dot: '#9ca3af', text: 'var(--st-off)' },
	unknown: { dot: '#9ca3af', text: 'var(--st-off)' }
};

export interface ActionButton {
	action: PowerAction;
	label: string;
	gui?: boolean;
	variant: 'primary' | 'secondary' | 'danger';
	confirm?: string;
}

const FORCE_OFF: ActionButton = {
	action: 'poweroff',
	label: 'Forceer uit',
	variant: 'danger',
	confirm: 'VM hard uitzetten? Niet-opgeslagen werk in de VM gaat verloren.'
};

/** Welke knoppen zinvol zijn in welke toestand (zelfde regels als backend/app/services/power.py). */
export function actionsFor(state: PowerState): ActionButton[] {
	switch (state) {
		case 'off':
			return [
				{ action: 'start', label: 'Starten', variant: 'primary' },
				{ action: 'start', label: 'Starten in VMware', gui: true, variant: 'secondary' }
			];
		case 'on':
			return [
				{ action: 'pause', label: 'Pauzeren', variant: 'secondary' },
				{ action: 'suspend', label: 'Suspend', variant: 'secondary' },
				{ action: 'shutdown', label: 'Afsluiten', variant: 'secondary' },
				FORCE_OFF
			];
		case 'paused':
			return [{ action: 'resume', label: 'Hervatten', variant: 'primary' }, FORCE_OFF];
		case 'suspended':
			return [{ action: 'start', label: 'Hervatten', variant: 'primary' }, FORCE_OFF];
		case 'unknown':
			return [{ action: 'start', label: 'Starten', variant: 'primary' }, FORCE_OFF];
	}
}

export const ACTION_BUSY: Record<PowerAction, string> = {
	start: 'Starten…',
	shutdown: 'Netjes afsluiten…',
	poweroff: 'Uitzetten…',
	suspend: 'Suspenden…',
	pause: 'Pauzeren…',
	resume: 'Hervatten…'
};

// ---------- VM ----------

const GUEST_OS: Record<string, string> = {
	'windows11-64': 'Windows 11 (64-bit)',
	'windows9-64': 'Windows 10 (64-bit)',
	'windows2019srvnext-64': 'Windows Server 2022',
	'ubuntu-64': 'Ubuntu (64-bit)',
	'debian12-64': 'Debian 12 (64-bit)',
	'otherlinux-64': 'Linux (64-bit)',
	'other5xlinux-64': 'Linux 5.x (64-bit)',
	'other24xlinux-64': 'Linux 2.4.x (64-bit)',
	'freebsd12-64': 'FreeBSD 12 (64-bit)',
	'freebsd13-64': 'FreeBSD 13 (64-bit)'
};

export function guestOsLabel(id: string | null): string {
	if (!id) return 'Onbekend OS';
	return GUEST_OS[id.toLowerCase()] ?? id;
}

export function formatMemory(mb: number | null): string {
	if (mb == null) return '? GB RAM';
	const gb = mb / 1024;
	return `${Number.isInteger(gb) ? gb : gb.toFixed(1).replace('.', ',')} GB RAM`;
}

/** "12,5 GB" (één decimaal, behalve bij hele getallen). */
export function formatGb(mb: number): string {
	const gb = mb / 1024;
	return `${Number.isInteger(gb) ? gb : gb.toFixed(1).replace('.', ',')} GB`;
}

/** Wat de draaiende VM's samen toegewezen krijgen. Gesuspend telt niet: dat staat op schijf. */
export function vmResourceUsage(vms: VMSummary[]): {
	count: number;
	cpus: number;
	memoryMb: number;
} {
	const active = vms.filter((v) => v.power_state === 'on' || v.power_state === 'paused');
	return {
		count: active.length,
		cpus: active.reduce((sum, v) => sum + (v.cpus ?? 0), 0),
		memoryMb: active.reduce((sum, v) => sum + (v.memory_mb ?? 0), 0)
	};
}

export function vmSubtitle(vm: VMSummary): string {
	const cpu = vm.cpus != null ? `${vm.cpus} vCPU` : '? vCPU';
	return `${guestOsLabel(vm.guest_os)} · ${cpu} · ${formatMemory(vm.memory_mb)}`;
}

export interface VmGroup {
	title: string;
	vms: VMSummary[];
}

/** Zijbalk: draaiende VM's (ook gepauzeerd/gesuspend) bovenaan, daarna de rest. */
export function groupVms(vms: VMSummary[], query = ''): VmGroup[] {
	const q = query.trim().toLowerCase();
	const match = q ? vms.filter((v) => v.name.toLowerCase().includes(q)) : vms;
	const sorted = [...match].sort((a, b) => a.name.localeCompare(b.name, 'nl'));
	const active = sorted.filter((v) => ['on', 'paused', 'suspended'].includes(v.power_state));
	const rest = sorted.filter((v) => !active.includes(v));
	return [
		{ title: 'Actief', vms: active },
		{ title: 'Uit', vms: rest }
	].filter((g) => g.vms.length > 0);
}

// ---------- Netwerk ----------

export const NETWORK_STYLE: Record<
	NetworkType,
	{ color: string; badgeBg: string; badgeFg: string; label: string; info: string }
> = {
	custom: {
		color: '#7c3aed',
		badgeBg: 'var(--net-custom-bg)',
		badgeFg: 'var(--net-custom-fg)',
		label: 'Intern',
		info: 'Alleen tussen VM’s. Geen verbinding met je pc of internet, tenzij een VM (bv. een firewall) routeert.'
	},
	lansegment: {
		color: '#7c3aed',
		badgeBg: 'var(--net-custom-bg)',
		badgeFg: 'var(--net-custom-fg)',
		label: 'LAN segment',
		info: 'Intern segment tussen VM’s, zonder DHCP van VMware.'
	},
	nat: {
		color: '#0891b2',
		badgeBg: 'var(--net-nat-bg)',
		badgeFg: 'var(--net-nat-fg)',
		label: 'NAT',
		info: 'VM’s gaan naar buiten via het IP van je pc, maar zijn van buitenaf niet bereikbaar.'
	},
	hostonly: {
		color: '#d97706',
		badgeBg: 'var(--net-hostonly-bg)',
		badgeFg: 'var(--net-hostonly-fg)',
		label: 'Host-only',
		info: 'VM’s en jouw pc kunnen elkaar bereiken, verder niets.'
	},
	bridged: {
		color: '#db2777',
		badgeBg: 'var(--net-bridged-bg)',
		badgeFg: 'var(--net-bridged-fg)',
		label: 'Bridged',
		info: 'VM krijgt een eigen IP van je router, alsof het een aparte pc is.'
	}
};

export function netmaskToPrefix(mask: string): number | null {
	const parts = mask.split('.').map(Number);
	if (parts.length !== 4 || parts.some((p) => !Number.isInteger(p) || p < 0 || p > 255))
		return null;
	const bits = parts.map((p) => p.toString(2).padStart(8, '0')).join('');
	if (!/^1*0*$/.test(bits)) return null; // geen geldig masker
	return bits.indexOf('0') === -1 ? 32 : bits.indexOf('0');
}

export function subnetLabel(net: Pick<Network, 'subnet' | 'netmask' | 'type'>): string {
	if (net.type === 'bridged') return 'zelfde als thuisnetwerk';
	if (!net.subnet) return 'subnet onbekend';
	const prefix = net.netmask ? netmaskToPrefix(net.netmask) : null;
	return prefix != null ? `${net.subnet}/${prefix}` : net.subnet;
}

export function internetLabel(net: Pick<Network, 'type' | 'internet'>): {
	text: string;
	color: string;
} {
	if (net.type === 'bridged')
		return { text: 'Internet: ja, en zichtbaar op je LAN', color: 'var(--net-bridged-fg)' };
	if (net.internet) return { text: 'Internet: ja (uitgaand)', color: 'var(--st-on)' };
	return { text: 'Internet: nee (direct)', color: 'var(--st-error)' };
}

export const IP_SOURCE_LABEL: Record<IpSource, string> = {
	tools: 'via VMware Tools',
	dhcp_lease: 'uit DHCP-lease',
	mactoip: 'vaste DHCP-koppeling',
	seen: 'gezien op het netwerk',
	unknown: 'onbekend'
};

/** "net nu", "5 min geleden", "2 u geleden" of een datum. */
export function timeAgo(iso: string, now: Date = new Date()): string {
	const then = new Date(iso);
	const minutes = Math.floor((now.getTime() - then.getTime()) / 60_000);
	if (Number.isNaN(minutes)) return '';
	if (minutes < 1) return 'net nu';
	if (minutes < 60) return `${minutes} min geleden`;
	if (minutes < 24 * 60) return `${Math.floor(minutes / 60)} u geleden`;
	return then.toLocaleString('nl-BE', { dateStyle: 'short', timeStyle: 'short' });
}

/** Bron van een IP voor naast het adres, bv. "gezien op het netwerk · 3 min geleden". */
export function ipSourceText(ip: IpInfo, now: Date = new Date()): string {
	const label = IP_SOURCE_LABEL[ip.source];
	return ip.source === 'seen' && ip.seen_at ? `${label} · ${timeAgo(ip.seen_at, now)}` : label;
}

/** Eén regel over de IP-sniffer-service voor de hostbalk; null = niets tonen. */
export function snifferText(info: IpSnifferInfo | null | undefined): string | null {
	if (!info) return null;
	switch (info.state) {
		case 'running': {
			if (!info.active) return 'IP-sniffer wacht: geen VM aan';
			const nets = info.networks.map((n) => n.replace('vmnet', 'VMnet')).join(', ');
			return `IP-sniffer actief${nets ? ` op ${nets}` : ''} · ${info.sightings} waarneming${info.sightings === 1 ? '' : 'en'}`;
		}
		case 'error':
			return `IP-sniffer: ${info.detail ?? 'fout'}`;
		default:
			return 'IP-sniffer niet geïnstalleerd (optioneel, zie README)';
	}
}

/** Andere VM's op hetzelfde netwerk (alleen verbonden adapters). */
/**
 * Andere VM's die nu actief zijn op hetzelfde netwerk (aan of gepauzeerd, adapter verbonden),
 * elk één keer, met een IP als we dat kennen. Uitgeschakelde VM's laten we weg: die kun je
 * nu toch niet bereiken.
 */
export function sameNetworkVms(
	networks: Network[],
	networkId: string,
	vmId: string
): { vm_id: string; vm_name: string; ip: IpInfo }[] {
	const net = networks.find((n) => n.id === networkId);
	if (!net) return [];
	const byVm = new Map<string, { vm_id: string; vm_name: string; ip: IpInfo }>();
	for (const m of net.vms) {
		if (m.vm_id === vmId || !m.connected || !isRunning(m.power_state)) continue;
		const known = byVm.get(m.vm_id);
		// Twee adapters van één VM op dit netwerk: die met een IP wint.
		if (!known || (!known.ip.address && m.ip.address))
			byVm.set(m.vm_id, { vm_id: m.vm_id, vm_name: m.vm_name, ip: m.ip });
	}
	return [...byVm.values()];
}

/** VM's die echt draaien (aan of gepauzeerd): die gebruiken het netwerk. */
export const isRunning = (state: PowerState) => state === 'on' || state === 'paused';

/**
 * Netwerkkaart filteren. "Alleen actief": alleen draaiende VM's met een verbonden adapter, en
 * alleen netwerken waar zo'n VM op zit. Zo zie je welke netwerken nu in gebruik zijn.
 */
export function networkView(
	networks: Network[],
	opts: { onlyActive: boolean; showDisconnected: boolean }
): { network: Network; vms: Network['vms']; hidden: number }[] {
	return networks
		.map((network) => {
			const vms = network.vms.filter((m) =>
				opts.onlyActive
					? m.connected && isRunning(m.power_state)
					: opts.showDisconnected || m.connected
			);
			return { network, vms, hidden: network.vms.length - vms.length };
		})
		.filter((row) => !opts.onlyActive || row.vms.length > 0);
}
