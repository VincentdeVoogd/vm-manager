"""Pydantic-modellen voor alle API-output.

Dit zijn onze eigen modellen: ruwe vmrest-JSON gaat nooit rechtstreeks naar de frontend.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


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
    UNKNOWN = "unknown"


class IpInfo(BaseModel):
    address: str | None = None
    source: IpSource = IpSource.UNKNOWN
    detail: str | None = Field(default=None, description="Extra uitleg, bv. 'lease verlopen'")


class Adapter(BaseModel):
    index: int = Field(description="N in ethernetN")
    network_id: str = Field(description="bv. 'vmnet3' of 'lan:<pvnID>'")
    network_name: str
    network_type: NetworkType
    mac: str | None
    connected_at_power_on: bool
    device: str | None = Field(default=None, description="Virtuele kaart, bv. e1000 of vmxnet3")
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


class ConsoleEnableRequest(BaseModel):
    # Expliciet bevestigen: deze actie wijzigt de .vmx (met backup).
    confirm: bool = Field(description="Moet true zijn")


class ConsoleSession(BaseModel):
    """Eenmalige toegang tot de console-WebSocket."""

    ws_path: str = Field(description="Pad van de WebSocket, met eenmalig ticket (30 s geldig)")
    password: str | None = Field(
        default=None, description="VNC-wachtwoord; None = de gebruiker moet het intypen"
    )


class VMDetail(VMSummary):
    path: str
    tools_running: bool | None = Field(
        default=None, description="None = onbekend (bv. VM staat uit)"
    )
    adapters: list[Adapter] = []
    console: ConsoleInfo = ConsoleInfo(enabled=False)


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
    internet: bool = Field(description="Directe internettoegang via VMware (NAT of bridged)")
    warning: str | None = None
    vms: list[NetworkMember] = []


class HostAdapter(BaseModel):
    name: str
    ipv4: list[str] = []
    mac: str | None = None
    is_up: bool
    is_virtual: bool = Field(description="True voor de VMware-adapters (VMnetX) op de host")


class HostInfo(BaseModel):
    hostname: str
    os: str
    hypervisor: str
    hypervisor_reachable: bool
    adapters: list[HostAdapter] = []


class DhcpLease(BaseModel):
    ip: str
    mac: str
    starts: datetime | None = None
    ends: datetime | None = None
    hostname: str | None = None
