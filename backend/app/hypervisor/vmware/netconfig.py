"""VMware-netwerkconfiguratie lezen (alleen lezen!).

Bestanden in ``C:\\ProgramData\\VMware``:
- ``vmnetdhcp.conf``   subnets + DHCP-ranges per VMnet (ISC dhcpd-formaat)
- ``vmnetdhcp.leases`` uitgedeelde leases (MAC → IP), tijden in UTC
- ``vmnetnat.conf``    welk VMnet de NAT-service gebruikt + gateway-IP
En in ``%APPDATA%\\VMware\\preferences.ini`` de namen van LAN segments.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.hypervisor.vmware.registry import RegistryVmnet
from app.hypervisor.vmware.vmx import parse_vmx
from app.models import DhcpLease


@dataclass(frozen=True)
class DhcpSubnet:
    subnet: str
    netmask: str
    range_start: str | None = None
    range_end: str | None = None
    router: str | None = None


@dataclass(frozen=True)
class NatConfig:
    device: str  # bv. "vmnet8" (bij Vincent: "vmnet3")
    gateway: str | None
    subnet: str | None
    netmask: str | None


def read_text_safe(path: Path) -> str | None:
    """Lees een bestand; None als het ontbreekt of we geen leesrechten hebben."""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _strip_comments(text: str) -> str:
    return "\n".join(line.split("#", 1)[0] for line in text.splitlines())


_SUBNET_RE = re.compile(r"subnet\s+([\d.]+)\s+netmask\s+([\d.]+)\s*\{(.*?)\}", re.S)
_HOST_RE = re.compile(r"host\s+(VMnet\d+)\s*\{", re.I)


def parse_dhcp_conf(text: str) -> dict[str, DhcpSubnet]:
    """Map 'vmnetN' → subnet. In VMware's bestand volgt op elk subnet-blok een
    ``host VMnetN { ... }``-blok dat zegt bij welk VMnet het subnet hoort."""
    text = _strip_comments(text)
    result: dict[str, DhcpSubnet] = {}
    for match in _SUBNET_RE.finditer(text):
        body = match.group(3)
        range_m = re.search(r"range\s+([\d.]+)\s+([\d.]+)\s*;", body)
        router_m = re.search(r"option\s+routers\s+([\d.]+)\s*;", body)
        host_m = _HOST_RE.search(text, match.end())
        if not host_m:
            continue
        # Alleen het eerstvolgende host-blok vóór een volgend subnet telt.
        next_subnet = _SUBNET_RE.search(text, match.end())
        if next_subnet and next_subnet.start() < host_m.start():
            continue
        result[host_m.group(1).lower()] = DhcpSubnet(
            subnet=match.group(1),
            netmask=match.group(2),
            range_start=range_m.group(1) if range_m else None,
            range_end=range_m.group(2) if range_m else None,
            router=router_m.group(1) if router_m else None,
        )
    return result


_LEASE_RE = re.compile(r"lease\s+([\d.]+)\s*\{(.*?)\}", re.S)


def _parse_lease_time(body: str, field: str) -> datetime | None:
    # Formaat: "starts 1 2026/12/07 10:19:33;" (weekdag, datum, tijd in UTC)
    m = re.search(rf"{field}\s+\d\s+(\d{{4}}/\d{{2}}/\d{{2}} \d{{2}}:\d{{2}}:\d{{2}})\s*;", body)
    if not m:
        return None
    return datetime.strptime(m.group(1), "%Y/%m/%d %H:%M:%S").replace(tzinfo=UTC)


def parse_leases(text: str) -> dict[str, DhcpLease]:
    """Map MAC (lowercase) → meest recente lease voor dat MAC-adres."""
    result: dict[str, DhcpLease] = {}
    for match in _LEASE_RE.finditer(_strip_comments(text)):
        body = match.group(2)
        mac_m = re.search(r"hardware\s+ethernet\s+([0-9a-fA-F:]{17})\s*;", body)
        if not mac_m:
            continue
        host_m = re.search(r'client-hostname\s+"([^"]*)"\s*;', body)
        lease = DhcpLease(
            ip=match.group(1),
            mac=mac_m.group(1).lower(),
            starts=_parse_lease_time(body, "starts"),
            ends=_parse_lease_time(body, "ends"),
            hostname=host_m.group(1) if host_m else None,
        )
        current = result.get(lease.mac)
        if current is None or _newer(lease, current):
            result[lease.mac] = lease
    return result


def _newer(a: DhcpLease, b: DhcpLease) -> bool:
    if a.starts is None:
        return False
    return b.starts is None or a.starts >= b.starts


def parse_nat_conf(text: str) -> NatConfig | None:
    section = None
    values: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].lower()
            continue
        if section == "host" and "=" in line:
            key, value = (part.strip() for part in line.split("=", 1))
            values[key.lower()] = value
    device = values.get("device")
    if not device:
        return None
    gateway = subnet = netmask = None
    if ip := values.get("ip"):
        try:
            iface = ipaddress.ip_interface(ip)
            gateway = str(iface.ip)
            subnet = str(iface.network.network_address)
            netmask = str(iface.network.netmask)
        except ValueError:
            pass
    return NatConfig(device=device.lower(), gateway=gateway, subnet=subnet, netmask=netmask)


def parse_lan_segment_names(preferences_text: str) -> dict[str, str]:
    """Map pvnID → naam uit preferences.ini (``pref.namedPVNs0.name`` / ``.pvnID``)."""
    prefs = parse_vmx(preferences_text)
    result: dict[str, str] = {}
    for key, value in prefs.items():
        m = re.fullmatch(r"pref\.namedpvns(\d+)\.pvnid", key)
        if m:
            name = prefs.get(f"pref.namedpvns{m.group(1)}.name")
            if name:
                result[value] = name
    return result


class VMwareNetConfig:
    """Leest alle netwerkbestanden van één VMware-installatie."""

    def __init__(
        self,
        data_dir: Path,
        user_dir: Path,
        registry: Callable[[], dict[str, RegistryVmnet]] | None = None,
    ) -> None:
        self.data_dir = data_dir
        self.user_dir = user_dir
        # Register-lezer apart meegeven: in tests geen echte pc-config binnenhalen.
        self._registry = registry

    def registry_vmnets(self) -> dict[str, RegistryVmnet]:
        return self._registry() if self._registry else {}

    def dhcp_subnets(self) -> dict[str, DhcpSubnet]:
        text = read_text_safe(self.data_dir / "vmnetdhcp.conf")
        return parse_dhcp_conf(text) if text else {}

    def leases(self) -> dict[str, DhcpLease]:
        text = read_text_safe(self.data_dir / "vmnetdhcp.leases")
        return parse_leases(text) if text else {}

    def nat(self) -> NatConfig | None:
        text = read_text_safe(self.data_dir / "vmnetnat.conf")
        return parse_nat_conf(text) if text else None

    def lan_segment_names(self) -> dict[str, str]:
        text = read_text_safe(self.user_dir / "preferences.ini")
        return parse_lan_segment_names(text) if text else {}
