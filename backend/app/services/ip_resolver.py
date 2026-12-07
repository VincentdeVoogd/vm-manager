"""IP-resolutie per adapter, ook zonder VMware Tools.

Volgorde (zie CLAUDE.md): 1. VMware Tools  2. DHCP-lease van VMware  3. mactoip  4. onbekend.
De bron gaat mee naar de UI, zodat je ziet hoe betrouwbaar het IP is.
"""

from __future__ import annotations

import ipaddress
from datetime import UTC, datetime

from app.models import DhcpLease, IpInfo, IpSource


def normalize_mac(mac: str) -> str:
    return mac.strip().lower().replace("-", ":")


class IpResolver:
    def __init__(
        self,
        leases: dict[str, DhcpLease] | None = None,
        mac_to_ip: dict[str, str] | None = None,
        now: datetime | None = None,
    ) -> None:
        self.leases = {normalize_mac(k): v for k, v in (leases or {}).items()}
        self.mac_to_ip = {normalize_mac(k): v for k, v in (mac_to_ip or {}).items()}
        self.now = now or datetime.now(UTC)

    def resolve(
        self,
        mac: str | None,
        tools_ips: dict[str, str | None] | None = None,
        network: ipaddress.IPv4Network | None = None,
    ) -> IpInfo:
        """``network`` = subnet van het netwerk waar de adapter nu aan hangt. Leases en
        mactoip tellen alleen als het IP daarin valt: een VM die van netwerk wisselde,
        houdt anders een oude lease uit het vorige netwerk."""
        if not mac:
            return IpInfo(detail="Adapter heeft geen MAC-adres")
        mac = normalize_mac(mac)

        if tools_ips and (ip := tools_ips.get(mac)):
            return IpInfo(address=ip, source=IpSource.TOOLS)
        tools_without_ipv4 = tools_ips is not None and mac in tools_ips

        def in_network(ip: str) -> bool:
            try:
                return network is not None and ipaddress.ip_address(ip) in network
            except ValueError:
                return False

        stale_lease = None
        if (lease := self.leases.get(mac)) and not in_network(lease.ip):
            stale_lease, lease = lease, None
        if lease:
            detail = None
            if lease.ends and lease.ends < self.now:
                detail = f"Lease verlopen ({lease.ends:%Y-%m-%d %H:%M} UTC); IP kan veranderd zijn"
            return IpInfo(address=lease.ip, source=IpSource.DHCP_LEASE, detail=detail)

        if (ip := self.mac_to_ip.get(mac)) and in_network(ip):
            return IpInfo(address=ip, source=IpSource.MAC_TO_IP)

        if tools_without_ipv4:
            return IpInfo(
                detail="VMware Tools draait, maar de gast heeft op deze adapter geen IPv4-adres "
                "(geen DHCP op dit netwerk en geen statisch IP ingesteld?)"
            )
        if stale_lease:
            return IpInfo(
                detail=f"Onbekend: oude lease {stale_lease.ip} hoort bij een ander netwerk"
            )
        return IpInfo(
            detail="Onbekend: geen VMware Tools en geen VMware-DHCP-lease "
            "(bv. bridged of statisch IP in de gast)"
        )
