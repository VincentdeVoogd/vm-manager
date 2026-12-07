from __future__ import annotations

import ipaddress
import socket
from datetime import UTC, datetime

from app.models import (
    Adapter,
    DhcpLease,
    IpInfo,
    IpSource,
    NetworkType,
    PowerState,
    VMDetail,
)
from app.services.ip_resolver import IpResolver, SeenIp
from app.services.network_map import BRIDGED_WARNING, NetworkDef, build_networks

MAC = "00:0c:29:aa:00:01"
NOW = datetime(2026, 12, 7, 10, 30, tzinfo=UTC)
NET = ipaddress.IPv4Network("10.0.0.0/24")
OTHER_NET = ipaddress.IPv4Network("192.168.200.0/24")


def _lease(ends: datetime) -> DhcpLease:
    return DhcpLease(ip="10.0.0.5", mac=MAC, ends=ends)


def test_ip_order_tools_first() -> None:
    r = IpResolver({MAC: _lease(NOW)}, {MAC: "10.0.0.9"}, now=NOW)
    assert r.resolve(MAC.upper(), {MAC: "10.0.0.1"}) == IpInfo(
        address="10.0.0.1", source=IpSource.TOOLS
    )


def test_ip_lease_then_mactoip_then_unknown() -> None:
    r = IpResolver({MAC: _lease(datetime(2026, 12, 7, 11, tzinfo=UTC))}, now=NOW)
    info = r.resolve(MAC, network=NET)
    assert (info.address, info.source, info.detail) == ("10.0.0.5", IpSource.DHCP_LEASE, None)

    r = IpResolver(mac_to_ip={MAC: "10.0.0.9"}, now=NOW)
    assert r.resolve(MAC, network=NET).source == IpSource.MAC_TO_IP

    info = IpResolver(now=NOW).resolve(MAC)
    assert info.address is None and info.source == IpSource.UNKNOWN and info.detail
    assert IpResolver().resolve(None).source == IpSource.UNKNOWN


def test_expired_lease_has_detail() -> None:
    r = IpResolver({MAC: _lease(datetime(2026, 1, 1, tzinfo=UTC))}, now=NOW)
    info = r.resolve(MAC, network=NET)
    assert info.address == "10.0.0.5" and "verlopen" in (info.detail or "")


def test_lease_or_mactoip_from_other_network_is_ignored() -> None:
    # VM verhuisde van NAT (10.0.0.x) naar VMnet5 (192.168.200.x): oude lease negeren.
    r = IpResolver({MAC: _lease(NOW)}, {MAC: "10.0.0.9"}, now=NOW)
    info = r.resolve(MAC, network=OTHER_NET)
    assert info.address is None and "ander netwerk" in (info.detail or "")
    # Netwerk zonder bekend subnet (custom VMnet zonder DHCP): ook geen lease gebruiken.
    assert r.resolve(MAC, network=None).address is None


def _vm(vm_id: str, net_id: str, net_type: NetworkType, connected: bool = True) -> VMDetail:
    return VMDetail(
        id=vm_id,
        name=vm_id,
        power_state=PowerState.ON,
        path="x.vmx",
        adapters=[
            Adapter(
                index=0,
                network_id=net_id,
                network_name=net_id,
                network_type=net_type,
                mac=None,
                connected_at_power_on=connected,
            )
        ],
    )


def test_build_networks_groups_and_sorts() -> None:
    defs = [
        NetworkDef("vmnet0", "Bridged", NetworkType.BRIDGED),
        NetworkDef("vmnet8", "NAT", NetworkType.NAT, dhcp=True),
        NetworkDef("vmnet1", "Host-only", NetworkType.HOST_ONLY),
    ]
    vms = [
        _vm("B", "vmnet0", NetworkType.BRIDGED),
        _vm("A", "vmnet10", NetworkType.CUSTOM),  # niet in defs → automatisch toegevoegd
        _vm("C", "vmnet2", NetworkType.CUSTOM),
        _vm("D", "lan:x", NetworkType.LAN_SEGMENT),
    ]
    nets = build_networks(defs, vms)
    assert [n.id for n in nets] == ["vmnet0", "vmnet8", "vmnet1", "vmnet2", "vmnet10", "lan:x"]
    by_id = {n.id: n for n in nets}
    assert by_id["vmnet0"].warning == BRIDGED_WARNING and by_id["vmnet0"].internet
    assert by_id["vmnet8"].internet and by_id["vmnet8"].warning is None
    assert not by_id["vmnet2"].internet
    assert [m.vm_id for m in by_id["vmnet10"].vms] == ["A"]
    assert by_id["vmnet1"].vms == []


def test_optional_network_only_when_used_and_warning_only_when_connected() -> None:
    defs = [
        NetworkDef("vmnet0", "Bridged", NetworkType.BRIDGED),
        NetworkDef("vmnet4", "VMnet4", NetworkType.CUSTOM, optional=True),
        NetworkDef("vmnet6", "VMnet6", NetworkType.CUSTOM, optional=True),
    ]
    vms = [
        _vm("A", "vmnet0", NetworkType.BRIDGED, connected=False),
        _vm("B", "vmnet4", NetworkType.CUSTOM),
    ]
    nets = {n.id: n for n in build_networks(defs, vms)}
    assert set(nets) == {"vmnet0", "vmnet4"}  # vmnet6: optioneel en ongebruikt
    assert nets["vmnet0"].warning is None  # adapter niet verbonden
    assert nets["vmnet0"].vms[0].connected is False


def test_tools_running_but_no_ipv4() -> None:
    # Echt geval (Kali op VMnet5): Tools meldt alleen een IPv6 link-local-adres.
    info = IpResolver(now=NOW).resolve(MAC, tools_ips={MAC: None})
    assert info.address is None and info.source == IpSource.UNKNOWN
    assert "geen IPv4" in (info.detail or "")
    # Een geldige lease in het juiste netwerk wint nog steeds.
    r = IpResolver({MAC: _lease(datetime(2026, 12, 7, 11, tzinfo=UTC))}, now=NOW)
    assert r.resolve(MAC, {MAC: None}, NET).source == IpSource.DHCP_LEASE


def test_host_adapters_filter_vpn_and_link_local() -> None:
    from types import SimpleNamespace
    from unittest.mock import patch

    import psutil

    from app.services import host

    def addr(family, address):
        return SimpleNamespace(family=family, address=address)

    addrs = {
        "Wi-Fi": [addr(socket.AF_INET, "10.0.0.5"), addr(psutil.AF_LINK, "AA-BB-CC-DD-EE-FF")],
        "Tailscale": [addr(socket.AF_INET, "169.254.83.107"), addr(psutil.AF_LINK, "11-22")],
        "Leeg": [addr(socket.AF_INET, "169.254.1.1")],  # niets bruikbaars → weggelaten
        "VMware Network Adapter VMnet3": [addr(socket.AF_INET, "192.168.92.1")],
    }
    stats = {name: SimpleNamespace(isup=True) for name in addrs}
    with (
        patch.object(psutil, "net_if_addrs", return_value=addrs),
        patch.object(psutil, "net_if_stats", return_value=stats),
    ):
        result = {a.name: a for a in host.host_adapters()}
    assert result["Wi-Fi"].ipv4 == ["10.0.0.5"] and not result["Wi-Fi"].is_virtual
    assert result["Wi-Fi"].mac == "aa:bb:cc:dd:ee:ff"
    assert result["Tailscale"].is_virtual and result["Tailscale"].ipv4 == []
    assert result["VMware Network Adapter VMnet3"].is_virtual
    assert "Leeg" not in result


# --- gezien op het netwerk (IP-sniffer) ----------------------------------------------------


def _seen(ip: str, minute: int, network: str = "vmnet11", mac: str = MAC) -> SeenIp:
    return SeenIp(network=network, mac=mac, ip=ip, last_seen=NOW.replace(minute=minute))


def test_seen_ip_only_on_same_network_and_newest_wins() -> None:
    r = IpResolver(
        now=NOW,
        seen=[_seen("10.0.0.7", 1), _seen("10.0.0.8", 20), _seen("172.16.0.1", 25, "vmnet3")],
    )
    info = r.resolve(MAC.upper(), network_id="vmnet11")
    assert (info.address, info.source) == ("10.0.0.8", IpSource.SEEN)
    assert info.seen_at == NOW.replace(minute=20)
    assert info.detail == "Eerder ook gezien: 10.0.0.7"
    # Ander netwerk of geen netwerk-id: geen waarneming gebruiken.
    assert r.resolve(MAC, network_id="vmnet5").source == IpSource.UNKNOWN
    assert r.resolve(MAC).source == IpSource.UNKNOWN


def test_seen_ip_after_tools_lease_and_mactoip() -> None:
    seen = [_seen("10.0.0.99", 29, "vmnet3")]
    r = IpResolver({MAC: _lease(datetime(2026, 12, 7, 11, tzinfo=UTC))}, now=NOW, seen=seen)
    assert r.resolve(MAC, network=NET, network_id="vmnet3").source == IpSource.DHCP_LEASE
    r = IpResolver(mac_to_ip={MAC: "10.0.0.9"}, now=NOW, seen=seen)
    assert r.resolve(MAC, network=NET, network_id="vmnet3").source == IpSource.MAC_TO_IP
    r = IpResolver(now=NOW, seen=seen)
    assert r.resolve(MAC, {MAC: "10.0.0.1"}, NET, "vmnet3").source == IpSource.TOOLS
    # Tools draait maar zonder IPv4 (Kali - User): de waarneming vult het gat.
    assert r.resolve(MAC, {MAC: None}, NET, "vmnet3").address == "10.0.0.99"


def test_seen_ip_beats_expired_lease_only_when_newer_and_different() -> None:
    expired = _lease(datetime(2026, 12, 7, 10, 0, tzinfo=UTC))  # NOW = 10:30
    newer = _seen("10.0.0.50", 15, "vmnet3")
    r = IpResolver({MAC: expired}, now=NOW, seen=[newer])
    assert r.resolve(MAC, network=NET, network_id="vmnet3").address == "10.0.0.50"
    # Zelfde IP gezien: gewoon de lease (met "verlopen"-uitleg) houden.
    r = IpResolver({MAC: expired}, now=NOW, seen=[_seen("10.0.0.5", 15, "vmnet3")])
    assert r.resolve(MAC, network=NET, network_id="vmnet3").source == IpSource.DHCP_LEASE
    # Lease nog geldig: lease wint.
    valid = _lease(datetime(2026, 12, 7, 11, tzinfo=UTC))
    r = IpResolver({MAC: valid}, now=NOW, seen=[newer])
    assert r.resolve(MAC, network=NET, network_id="vmnet3").address == "10.0.0.5"
