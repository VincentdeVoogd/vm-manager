"""Pydantic-modellen voor alle API-output.

Dit zijn onze eigen modellen: ruwe vmrest-JSON gaat nooit rechtstreeks naar de frontend.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field, SecretStr, field_validator


class PowerState(StrEnum):
    ON = "on"
    OFF = "off"
    SUSPENDED = "suspended"
    PAUSED = "paused"
    UNKNOWN = "unknown"


class PowerAction(StrEnum):
    START = "start"  # aanzetten (of hervatten na suspend)
    SHUTDOWN = "shutdown"  # netjes afsluiten via het gast-OS (VMware Tools nodig)
    POWER_OFF = "poweroff"  # forceer uit (stekker eruit)
    SUSPEND = "suspend"
    PAUSE = "pause"
    RESUME = "resume"  # hervatten na pauze


class PowerRequest(BaseModel):
    action: PowerAction
    gui: bool = Field(
        default=False,
        description="Alleen bij start: open de VM ook in het VMware Workstation-venster",
    )


class NetworkType(StrEnum):
    BRIDGED = "bridged"  # VMnet0: VM zit rechtstreeks op het fysieke (thuis)netwerk
    NAT = "nat"  # internet via NAT van de host
    HOST_ONLY = "hostonly"  # alleen VM's + host
    CUSTOM = "custom"  # VMnetX zonder host-adapter: puur intern
    LAN_SEGMENT = "lansegment"  # intern segment zonder DHCP


class IpSource(StrEnum):
    TOOLS = "tools"  # gerapporteerd door VMware Tools
    DHCP_LEASE = "dhcp_lease"  # uit vmnetdhcp.leases (MAC → IP)
    MAC_TO_IP = "mactoip"  # statische DHCP-koppeling in VMware
    SEEN = "seen"  # gezien op het netwerk (IP-sniffer-service)
    UNKNOWN = "unknown"


class IpInfo(BaseModel):
    address: str | None = None
    source: IpSource = IpSource.UNKNOWN
    detail: str | None = Field(default=None, description="Extra uitleg, bv. 'lease verlopen'")
    seen_at: datetime | None = Field(
        default=None, description="Bij bron 'seen': wanneer dit IP het laatst gezien werd"
    )


class Adapter(BaseModel):
    index: int = Field(description="N in ethernetN")
    network_id: str = Field(description="bv. 'vmnet3' of 'lan:<pvnID>'")
    network_name: str
    network_type: NetworkType
    mac: str | None
    connected_at_power_on: bool
    device: str | None = Field(default=None, description="Virtuele kaart, bv. e1000 of vmxnet3")
    label: str | None = Field(
        default=None, description="Zelfgekozen netwerknaam uit Workstation (displayName)"
    )
    ip: IpInfo = IpInfo()


class VMSummary(BaseModel):
    id: str
    name: str
    power_state: PowerState
    guest_os: str | None = None
    cpus: int | None = None
    memory_mb: int | None = None
    encrypted: bool = Field(
        default=False,
        description="Versleutelde VM (bv. door vTPM): vmrest en de .vmx geven dan weinig prijs",
    )
    is_template: bool = Field(
        default=False, description="Template-modus van Workstation (templateVM in de .vmx)"
    )


class ConsoleInfo(BaseModel):
    """Status van de VNC-console van een VM."""

    enabled: bool = Field(description="VNC staat aan in de .vmx")
    port: int | None = None
    local_only: bool = Field(
        default=False,
        description="Luistert alleen op 127.0.0.1. False terwijl enabled = ook bereikbaar "
        "vanaf het netwerk (VMware zonder RemoteDisplay.vnc.ip)",
    )
    password_known: bool = Field(
        default=False, description="De backend kent het wachtwoord (anders vraagt de UI het)"
    )
    physical_keymap: bool = Field(
        default=False,
        description="De .vmx gebruikt onze toetsentabel (nodig voor de <>-toets in de modus "
        "'fysieke toetsen'); bijwerken kan door de console opnieuw aan te zetten",
    )


class ConsoleEnableRequest(BaseModel):
    # Expliciet bevestigen: deze actie wijzigt de .vmx (met backup).
    confirm: bool = Field(description="Moet true zijn")


class ConsoleSession(BaseModel):
    """Eenmalige toegang tot de console-WebSocket."""

    ws_path: str = Field(description="Pad van de WebSocket, met eenmalig ticket (30 s geldig)")
    password: str | None = Field(
        default=None, description="VNC-wachtwoord; None = de gebruiker moet het intypen"
    )


class AdapterSetting(BaseModel):
    """Gewenste toestand van één netwerkadapter."""

    index: int | None = Field(default=None, ge=0, le=9, description="None = nieuwe adapter")
    network_id: str = Field(
        pattern=r"^(vmnet\d{1,2}|lan:[0-9A-Za-z ?-]{1,80})$",
        description="Netwerk zoals in GET /api/networks, bv. 'vmnet3' of 'lan:<pvnID>'",
    )
    connected_at_power_on: bool = True


class VMSettings(BaseModel):
    """Hardware die je in VM Manager kunt wijzigen (alleen als de VM uit staat)."""

    cpus: int = Field(ge=1, le=64)
    memory_mb: int = Field(ge=4, le=1_048_576, multiple_of=4)
    adapters: list[AdapterSetting] = Field(
        max_length=10, description="Volledige lijst: adapters die ontbreken, worden verwijderd"
    )
    iso_path: str | None = Field(
        default=None,
        max_length=260,
        description="ISO in het cd-station bij het starten; None = geen ISO",
    )
    cd_available: bool = Field(
        default=False, description="Alleen lezen: heeft de VM een cd-station"
    )
    live_networks: list[str] | None = Field(
        default=None,
        description=(
            "Alleen lezen: de VM draait. Dan kan alleen het netwerk van een bestaande adapter "
            "wisselen, en alleen naar deze netwerken. None = de VM staat uit (alles kan)."
        ),
    )

    @field_validator("adapters")
    @classmethod
    def _unique_indexes(cls, adapters: list[AdapterSetting]) -> list[AdapterSetting]:
        indexes = [a.index for a in adapters if a.index is not None]
        if len(indexes) != len(set(indexes)):
            raise ValueError("Elke adapter mag maar één keer voorkomen")
        return adapters


class VMDetail(VMSummary):
    path: str
    tools_running: bool | None = Field(
        default=None, description="None = onbekend (bv. VM staat uit)"
    )
    adapters: list[Adapter] = []
    console: ConsoleInfo = ConsoleInfo(enabled=False)
    linked_clone_of: str | None = Field(
        default=None, description="Naam van de VM waarvan dit een gekoppelde kloon is"
    )
    linked_clones: list[str] = Field(
        default=[], description="Gekoppelde klonen die deze VM nodig hebben (niet verwijderbaar)"
    )


SNAPSHOT_ID_PATTERN = r"^[0-9]{1,10}$"


class Snapshot(BaseModel):
    id: str = Field(description="uid uit het .vmsd-bestand")
    name: str
    description: str | None = None
    created: datetime | None = None
    parent_id: str | None = None
    is_current: bool = Field(description="De VM staat nu op (een toestand na) deze snapshot")
    actionable: bool = Field(
        default=True,
        description="False als vmrun deze snapshot niet eenduidig kan aanspreken "
        "(bv. een '/' in de naam van deze snapshot of een ouder)",
    )
    with_memory: bool = Field(default=False, description="Genomen terwijl de VM aanstond")
    used_by_clones: list[str] = Field(
        default=[], description="Namen van gekoppelde klonen die deze snapshot nodig hebben"
    )


class PendingSnapshot(BaseModel):
    """Snapshot van een draaiende VM: de snapshot bestaat al, maar VMware schrijft het
    geheugen nog weg (kan minuten duren). Andere acties op de VM wachten tot dat klaar is."""

    name: str
    started: datetime


class SnapshotList(BaseModel):
    supported: bool = Field(
        default=True, description="False bij versleutelde VM's (vmrun vraagt dan het wachtwoord)"
    )
    current_id: str | None = None
    snapshots: list[Snapshot] = Field(default=[], description="In aanmaakvolgorde")
    pending: PendingSnapshot | None = None
    background_error: str | None = Field(
        default=None, description="Fout van een snapshot die op de achtergrond afliep (één keer)"
    )


class SnapshotCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)

    @field_validator("name")
    @classmethod
    def _valid_name(cls, value: str) -> str:
        # vmrun gebruikt "/" als padscheiding; "-" vooraan kan als optie gelezen worden.
        if value != value.strip():
            raise ValueError("geen spaties aan het begin of einde")
        if "/" in value or '"' in value or "\\" in value:
            raise ValueError('de tekens / \\ en " zijn niet toegestaan')
        if value.startswith("-"):
            raise ValueError("mag niet met '-' beginnen")
        if not value.isprintable():
            raise ValueError("alleen gewone tekens")
        return value


class SnapshotRevert(BaseModel):
    # Terugzetten gooit de huidige toestand weg: expliciet bevestigen.
    confirm: bool


class CloneType(StrEnum):
    LINKED = "linked"  # deelt de schijf met de snapshot van het origineel: snel en klein
    FULL = "full"  # volledige, onafhankelijke kopie


# Namen die Windows niet als map- of bestandsnaam toelaat.
_RESERVED_NAMES = {"con", "prn", "aux", "nul"} | {
    f"{d}{n}" for d in ("com", "lpt") for n in range(1, 10)
}
_FORBIDDEN_NAME_CHARS = '<>:"/\\|?*'


class CloneRequest(BaseModel):
    name: str = Field(min_length=1, max_length=64, description="Naam = ook mapnaam van de kloon")
    type: CloneType = CloneType.LINKED
    snapshot_id: str | None = Field(
        default=None,
        pattern=SNAPSHOT_ID_PATTERN,
        description="Kloon van deze snapshot. Verplicht bij 'linked'; zonder snapshot kloont "
        "'full' de huidige toestand (VM moet dan uit staan).",
    )

    @field_validator("name")
    @classmethod
    def _valid_name(cls, value: str) -> str:
        # De naam wordt een map en een bestandsnaam: alleen wat Windows overal toelaat,
        # en nooit iets dat een pad kan worden ("..", backslash, "/").
        if value != value.strip() or value.endswith("."):
            raise ValueError("geen spaties aan begin/einde en geen punt op het einde")
        if any(c in _FORBIDDEN_NAME_CHARS for c in value) or not value.isprintable():
            raise ValueError(f"deze tekens zijn niet toegestaan: {' '.join(_FORBIDDEN_NAME_CHARS)}")
        if value.startswith(("-", ".")):
            raise ValueError("mag niet met '-' of '.' beginnen")
        if value.split(".")[0].lower() in _RESERVED_NAMES:
            raise ValueError("gereserveerde naam in Windows")
        return value


class TemplateRequest(BaseModel):
    template: bool
    # Wijzigt de .vmx (met backup): expliciet bevestigen.
    confirm: bool


class StatusEvent(BaseModel):
    """Bericht op de live-status-WebSocket: de volledige VM-lijst (klein genoeg)."""

    vms: list[VMSummary]
    error: str | None = Field(default=None, description="bv. vmrest tijdelijk niet bereikbaar")


class EventsSession(BaseModel):
    ws_path: str = Field(description="WebSocket-pad met eenmalig ticket (30 s geldig)")


class NetworkMember(BaseModel):
    vm_id: str
    vm_name: str
    power_state: PowerState
    adapter_index: int
    mac: str | None
    connected: bool = Field(description="Adapter verbonden bij opstarten")
    ip: IpInfo


class Network(BaseModel):
    id: str
    name: str
    type: NetworkType
    subnet: str | None = None
    netmask: str | None = None
    gateway: str | None = None
    dhcp: bool = False
    label: str | None = Field(
        default=None,
        description="Zelfgekozen naam uit Workstation: de meest gebruikte bij de adapters",
    )
    internet: bool = Field(description="Directe internettoegang via VMware (NAT of bridged)")
    warning: str | None = None
    vms: list[NetworkMember] = []


class HostAdapter(BaseModel):
    name: str
    ipv4: list[str] = []
    mac: str | None = None
    is_up: bool
    is_virtual: bool = Field(description="True voor de VMware-adapters (VMnetX) op de host")


class HostMemory(BaseModel):
    total_mb: int
    available_mb: int


class HostInfo(BaseModel):
    hostname: str
    os: str
    hypervisor: str
    hypervisor_reachable: bool
    adapters: list[HostAdapter] = []
    ip_sniffer: IpSnifferInfo | None = None
    memory: HostMemory | None = Field(default=None, description="Geheugen van de pc zelf")


class IpSnifferState(StrEnum):
    NOT_INSTALLED = "not_installed"  # geen pipe: niet geïnstalleerd of gestopt
    RUNNING = "running"
    ERROR = "error"


class IpSnifferInfo(BaseModel):
    """Toestand van de optionele IP-sniffer-service (zie backend/README.md)."""

    state: IpSnifferState
    detail: str | None = None
    active: bool = Field(
        default=False, description="Luistert nu mee (alleen zolang er een VM draait)"
    )
    networks: list[str] = Field(default=[], description="VMnets die de service bewaakt")
    sightings: int = 0


class DhcpLease(BaseModel):
    ip: str
    mac: str
    starts: datetime | None = None
    ends: datetime | None = None
    hostname: str | None = None


class SetupStatus(BaseModel):
    """Is de backend klaar om met VMware te praten? Voor het instelscherm van de app."""

    ready: bool
    hypervisor: str
    vmrest_configured: bool | None = Field(
        default=None, description="Is 'vmrest -C' ooit uitgevoerd (vmrest.cfg bestaat)?"
    )
    vmrest_reachable: bool = False
    authenticated: bool = False
    user: str | None = None
    message: str | None = None


class VmrestCredentials(BaseModel):
    """Gebruiker + wachtwoord zoals ingesteld met 'vmrest -C'."""

    # Basic auth: een ':' in de gebruikersnaam kan niet, en geen spaties of stuurtekens.
    user: str = Field(min_length=1, max_length=64, pattern=r"^[^\s:\x00-\x1f]+$")
    password: SecretStr = Field(min_length=1, max_length=256)
