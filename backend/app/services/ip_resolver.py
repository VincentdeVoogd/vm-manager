"""IP-resolutie per adapter, ook zonder VMware Tools.

Volgorde (zie CLAUDE.md): 1. VMware Tools  2. DHCP-lease van VMware  3. mactoip  4. onbekend.
De bron gaat mee naar de UI, zodat je ziet hoe betrouwbaar het IP is.
"""

from __future__ import annotations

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

    def resolve(self, mac: str | None, tools_ips: dict[str, str] | None = None) -> IpInfo:
        if not mac:
            return IpInfo(detail="Adapter heeft geen MAC-adres")
        mac = normalize_mac(mac)

        if tools_ips and (ip := tools_ips.get(mac)):
            return IpInfo(address=ip, source=IpSource.TOOLS)

        if lease := self.leases.get(mac):
            detail = None
            if lease.ends and lease.ends < self.now:
                detail = f"Lease verlopen ({lease.ends:%Y-%m-%d %H:%M} UTC); IP kan veranderd zijn"
            return IpInfo(address=lease.ip, source=IpSource.DHCP_LEASE, detail=detail)

        if ip := self.mac_to_ip.get(mac):
            return IpInfo(address=ip, source=IpSource.MAC_TO_IP)

        return IpInfo(
            detail="Onbekend: geen VMware Tools en geen VMware-DHCP-lease "
            "(bv. bridged of statisch IP in de gast)"
        )
