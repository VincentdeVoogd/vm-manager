from __future__ import annotations

import ipaddress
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
from app.services.ip_resolver import IpResolver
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
