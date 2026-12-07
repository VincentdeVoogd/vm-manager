from __future__ import annotations

from datetime import UTC, datetime

from app.hypervisor.vmware.netconfig import (
    VMwareNetConfig,
    parse_dhcp_conf,
    parse_leases,
    parse_nat_conf,
)
from app.hypervisor.vmware.vmx import adapters_from_vmx, guest_info, parse_vmx, read_vmx


def test_parse_vmx_is_case_insensitive_and_ignores_junk() -> None:
    vmx = parse_vmx('displayName = "A"\n# comment\ngarbage line\nmemsize = "512"\n')
    assert vmx == {"displayname": "A", "memsize": "512"}


def test_vmx_adapters(fixtures) -> None:
    adapters = adapters_from_vmx(read_vmx(fixtures / "router.vmx"))
    assert [a.index for a in adapters] == [0, 1, 2]  # ethernet3.present = FALSE
    nat, custom, lan = adapters
    assert nat.connection_type == "nat" and nat.mac == "00:0c:29:aa:00:01"
    assert custom.vnet == "vmnet2"
    assert lan.connection_type == "pvn" and lan.pvn_id.startswith("52 aa")
    assert lan.mac == "00:50:56:00:00:03"  # statisch adres wint van generated
    assert lan.start_connected is False and nat.start_connected is True


def test_vmx_default_connection_type_is_bridged(fixtures) -> None:
    adapters = adapters_from_vmx(read_vmx(fixtures / "kali.vmx"))
    assert adapters[1].connection_type == "bridged"


def test_guest_info(fixtures) -> None:
    assert guest_info(read_vmx(fixtures / "kali.vmx")) == ("Kali", "otherlinux-64", 4, 2048)
    assert guest_info({}) == (None, None, None, None)


def test_parse_dhcp_conf(fixtures) -> None:
    subnets = parse_dhcp_conf((fixtures / "vmnetdhcp.conf").read_text())
    assert set(subnets) == {"vmnet1", "vmnet3"}
    assert subnets["vmnet3"].subnet == "192.168.92.0"
    assert subnets["vmnet3"].router == "192.168.92.2"
    assert subnets["vmnet1"].range_start == "192.168.56.128"
    assert subnets["vmnet1"].router is None


def test_parse_leases_keeps_newest_per_mac(fixtures) -> None:
    leases = parse_leases((fixtures / "vmnetdhcp.leases").read_text())
    lease = leases["00:0c:29:aa:00:01"]
    assert lease.ip == "192.168.92.137"
    assert lease.hostname == "router"
    assert lease.ends == datetime(2026, 12, 7, 10, 49, 33, tzinfo=UTC)
    assert leases["00:0c:29:bb:00:01"].hostname is None


def test_parse_nat_conf(fixtures) -> None:
    nat = parse_nat_conf((fixtures / "vmnetnat.conf").read_text())
    assert nat is not None
    assert (nat.device, nat.gateway, nat.subnet, nat.netmask) == (
        "vmnet3",
        "192.168.92.2",
        "192.168.92.0",
        "255.255.255.0",
    )
    assert parse_nat_conf("[host]\n") is None


def test_netconfig_reads_files_and_tolerates_missing(fixtures, tmp_path) -> None:
    cfg = VMwareNetConfig(fixtures, fixtures)
    assert cfg.lan_segment_names() == {"52 aa bb cc dd ee ff 00-11 22 33 44 55 66 77 88": "DMZ"}
    empty = VMwareNetConfig(tmp_path, tmp_path)
    assert empty.leases() == {} and empty.nat() is None and empty.dhcp_subnets() == {}
