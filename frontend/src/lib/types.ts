// Spiegel van de Pydantic-modellen in backend/app/models.py.

export type PowerState = 'on' | 'off' | 'suspended' | 'paused' | 'unknown';
export type PowerAction = 'start' | 'shutdown' | 'poweroff' | 'suspend' | 'pause' | 'resume';
export type NetworkType = 'bridged' | 'nat' | 'hostonly' | 'custom' | 'lansegment';
export type IpSource = 'tools' | 'dhcp_lease' | 'mactoip' | 'seen' | 'unknown';

export interface IpInfo {
	address: string | null;
	source: IpSource;
	detail: string | null;
	/** Bij bron 'seen': wanneer de IP-sniffer dit IP het laatst zag (ISO 8601) */
	seen_at?: string | null;
}

export interface Adapter {
	index: number;
	network_id: string;
	network_name: string;
	network_type: NetworkType;
	mac: string | null;
	connected_at_power_on: boolean;
	device: string | null;
	ip: IpInfo;
	/** Zelfgekozen netwerknaam uit Workstation (displayName), bv. "192.168.3.0" */
	label: string | null;
}

export interface VMSummary {
	id: string;
	name: string;
	power_state: PowerState;
	guest_os: string | null;
	cpus: number | null;
	memory_mb: number | null;
	encrypted: boolean;
	/** Template-modus van Workstation (templateVM in de .vmx) */
	is_template: boolean;
}

export interface ConsoleInfo {
	enabled: boolean;
	port: number | null;
	/** false terwijl enabled: VMware luistert ook op het netwerk (0.0.0.0) */
	local_only: boolean;
	password_known: boolean;
	/** De .vmx gebruikt onze toetsentabel (nodig voor de <>-toets in de modus 'fysiek') */
	physical_keymap: boolean;
}

export interface ConsoleSession {
	/** WebSocket-pad met eenmalig ticket (30 s geldig) */
	ws_path: string;
	password: string | null;
}

export interface VMDetail extends VMSummary {
	path: string;
	tools_running: boolean | null;
	adapters: Adapter[];
	console: ConsoleInfo;
	/** Naam van de VM waarvan dit een gekoppelde kloon is */
	linked_clone_of: string | null;
	/** Gekoppelde klonen die deze VM nodig hebben (dan niet verwijderbaar) */
	linked_clones: string[];
}

export interface NetworkMember {
	vm_id: string;
	vm_name: string;
	power_state: PowerState;
	adapter_index: number;
	mac: string | null;
	connected: boolean;
	ip: IpInfo;
}

export interface Network {
	id: string;
	name: string;
	type: NetworkType;
	subnet: string | null;
	netmask: string | null;
	gateway: string | null;
	dhcp: boolean;
	/** Zelfgekozen naam uit Workstation (meest gebruikte bij de adapters) */
	label: string | null;
	internet: boolean;
	warning: string | null;
	vms: NetworkMember[];
}

export interface HostAdapter {
	name: string;
	ipv4: string[];
	mac: string | null;
	is_up: boolean;
	is_virtual: boolean;
}

export interface HostInfo {
	hostname: string;
	os: string;
	hypervisor: string;
	hypervisor_reachable: boolean;
	adapters: HostAdapter[];
	ip_sniffer?: IpSnifferInfo | null;
	/** Werkgeheugen van de pc zelf */
	memory?: { total_mb: number; available_mb: number } | null;
}

export interface IpSnifferInfo {
	state: 'not_installed' | 'running' | 'error';
	detail: string | null;
	/** Luistert nu mee (alleen zolang er een VM draait) */
	active: boolean;
	/** VMnets die de service bewaakt */
	networks: string[];
	sightings: number;
}

export interface Snapshot {
	id: string;
	name: string;
	description: string | null;
	/** ISO-datum (UTC) */
	created: string | null;
	parent_id: string | null;
	is_current: boolean;
	/** false: vmrun kan hem niet eenduidig aanspreken ('/' in een naam) */
	actionable: boolean;
	/** genomen terwijl de VM aanstond */
	with_memory: boolean;
	/** gekoppelde klonen die deze snapshot nodig hebben (dan niet verwijderbaar) */
	used_by_clones: string[];
}

/** Snapshot van een draaiende VM: bestaat al, maar VMware schrijft het geheugen nog weg. */
export interface PendingSnapshot {
	name: string;
	/** ISO-datum (UTC) */
	started: string;
}

export interface SnapshotList {
	/** false bij versleutelde VM's */
	supported: boolean;
	current_id: string | null;
	snapshots: Snapshot[];
	pending: PendingSnapshot | null;
	/** fout van een snapshot die op de achtergrond afliep (wordt één keer gemeld) */
	background_error: string | null;
}

export type CloneType = 'linked' | 'full';

export interface CloneRequest {
	name: string;
	type: CloneType;
	/** verplicht bij 'linked'; zonder snapshot kloont 'full' de huidige toestand (VM uit) */
	snapshot_id: string | null;
}

/** Bericht op de live-status-WebSocket */
export interface StatusEvent {
	vms: VMSummary[];
	/** bv. vmrest tijdelijk niet bereikbaar (de lijst is dan de laatst bekende) */
	error: string | null;
}

export interface EventsSession {
	/** WebSocket-pad met eenmalig ticket (30 s geldig) */
	ws_path: string;
}

/** GET /api/setup: kan de backend aan de slag, of moet het instelscherm eerst? */
export interface SetupStatus {
	ready: boolean;
	hypervisor: string;
	vmrest_configured: boolean | null;
	vmrest_reachable: boolean;
	authenticated: boolean;
	user: string | null;
	message: string | null;
}

/** Gewenste toestand van een netwerkadapter (index null = nieuwe adapter). */
export interface AdapterSetting {
	index: number | null;
	network_id: string;
	connected_at_power_on: boolean;
}

/** Wijzigbare hardware; alleen als de VM uit staat (backend maakt eerst een backup). */
export interface VMSettings {
	/** Alleen lezen: VM draait; alleen naar deze netwerken kan een adapter nu wisselen. */
	live_networks?: string[] | null;
	cpus: number;
	memory_mb: number;
	adapters: AdapterSetting[];
	iso_path: string | null;
	/** Alleen lezen: heeft de VM een cd-station. */
	cd_available: boolean;
}

/** Zelf getekende verbinding in de topologie (bv. een Tailscale-tunnel). */
export interface TopologyLink {
	id: string;
	a: string;
	b: string;
	label: string;
}
