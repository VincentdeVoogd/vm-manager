"""IP-resolutie per adapter, ook zonder VMware Tools.

Volgorde (zie CLAUDE.md): 1. VMware Tools  2. DHCP-lease van VMware  3. mactoip
4. gezien op het netwerk (optionele IP-sniffer-service)  5. onbekend.
Een verlopen lease verliest van een recentere waarneming met een ander IP.
De bron gaat mee naar de UI, zodat je ziet hoe betrouwbaar het IP is.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime

from app.models import DhcpLease, IpInfo, IpSource


def normalize_mac(mac: str) -> str:
    return mac.strip().lower().replace("-", ":")


@dataclass(frozen=True)
class SeenIp:
    """Waarneming van de IP-sniffer: op ``network`` gebruikte ``mac`` dit ``ip``."""

    network: str
    mac: str
    ip: str
    last_seen: datetime


class IpResolver:
    def __init__(
        self,
        leases: dict[str, DhcpLease] | None = None,
        mac_to_ip: dict[str, str] | None = None,
        now: datetime | None = None,
        seen: Iterable[SeenIp] = (),
    ) -> None:
        self.leases = {normalize_mac(k): v for k, v in (leases or {}).items()}
        self.mac_to_ip = {normalize_mac(k): v for k, v in (mac_to_ip or {}).items()}
        self.now = now or datetime.now(UTC)
        # Per (netwerk, MAC) alle gezien IP's, nieuwste eerst.
        self.seen: dict[tuple[str, str], list[SeenIp]] = {}
        for s in seen:
            self.seen.setdefault((s.network, normalize_mac(s.mac)), []).append(s)
        for items in self.seen.values():
            items.sort(key=lambda s: s.last_seen, reverse=True)

    def _seen_info(self, items: list[SeenIp]) -> IpInfo:
        latest = items[0]
        others = sorted({s.ip for s in items[1:]} - {latest.ip})
        detail = f"Eerder ook gezien: {', '.join(others)}" if others else None
        return IpInfo(
            address=latest.ip, source=IpSource.SEEN, seen_at=latest.last_seen, detail=detail
        )

    def resolve(
        self,
        mac: str | None,
        tools_ips: dict[str, str | None] | None = None,
        network: ipaddress.IPv4Network | None = None,
        network_id: str | None = None,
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

        # Waarnemingen tellen alleen op het netwerk waar de adapter nu aan hangt.
        seen = self.seen.get((network_id, mac), []) if network_id else []

        stale_lease = None
        if (lease := self.leases.get(mac)) and not in_network(lease.ip):
            stale_lease, lease = lease, None
        if lease:
            expired = lease.ends is not None and lease.ends < self.now
            if expired and seen and seen[0].ip != lease.ip and seen[0].last_seen > lease.ends:
                return self._seen_info(seen)
            detail = None
            if expired:
                detail = f"Lease verlopen ({lease.ends:%Y-%m-%d %H:%M} UTC); IP kan veranderd zijn"
            return IpInfo(address=lease.ip, source=IpSource.DHCP_LEASE, detail=detail)

        if (ip := self.mac_to_ip.get(mac)) and in_network(ip):
            return IpInfo(address=ip, source=IpSource.MAC_TO_IP)

        if seen:
            return self._seen_info(seen)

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
