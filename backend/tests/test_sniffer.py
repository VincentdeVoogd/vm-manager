"""Parser voor vnetsniffer-uitvoer (fixture: echte opname op VMnet3, ingekort)."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.hypervisor.vmware.sniffer import Sighting, parse_line, parse_output

FIXTURE = Path(__file__).parent / "fixtures" / "vnetsniffer-vmnet3.txt"
PFSENSE = "00:0c:29:00:1a:37"
NAT_GW = "00:50:56:fe:d0:bf"
HOST = "00:50:56:c0:00:03"


def _lines() -> list[str]:
    return FIXTURE.read_text(encoding="utf-8").splitlines()


def test_real_capture_with_subnet() -> None:
    assert parse_output(_lines(), "192.168.92.0/24") == [
        Sighting(PFSENSE, "192.168.92.138", "ip"),
        Sighting(NAT_GW, "192.168.92.2", "ip"),
        Sighting(HOST, "192.168.92.1", "arp"),
    ]


def test_without_subnet_only_arp_is_trusted() -> None:
    assert parse_output(_lines()) == [Sighting(HOST, "192.168.92.1", "arp")]


def test_traffic_from_outside_the_subnet_is_ignored() -> None:
    # Antwoord van internet: MAC van de NAT-gateway, IP van elders → geen koppeling.
    line = (
        f"len   60 src {NAT_GW} dst {PFSENSE} IP src 1.1.1.1         dst 192.168.92.138  "
        "ICMP ping reply"
    )
    assert parse_line(line) is None
    assert parse_output([line], "192.168.92.0/24") == []


@pytest.mark.parametrize(
    "ip",
    ["0.0.0.0", "255.255.255.255", "192.168.92.255", "224.0.0.251", "169.254.1.2", "127.0.0.1"],
)
def test_unusable_addresses(ip: str) -> None:
    arp = f"len   42 src {PFSENSE} dst ff:ff:ff:ff:ff:ff ARP sender {PFSENSE} {ip} target x"
    ip_line = f"len   42 src {PFSENSE} dst {NAT_GW} IP src {ip} dst 192.168.92.2 UDP"
    assert parse_output([arp, ip_line], "192.168.92.0/24") == []


def test_noise_and_uppercase() -> None:
    lines = [
        f"  {PFSENSE} 08 00 4d d2 a8 04 02 29 00 ",  # hexdump
        "len   43 src 00:0c:29:00:1a:37 dst 00:50:56:fe:d0:bf IP src 1",  # afgebroken
        "",
        "willekeurige tekst",
        f"len   42 src {PFSENSE.upper()} dst FF:FF:FF:FF:FF:FF ARP sender {PFSENSE.upper()} "
        "192.168.92.138  target 00:00:00:00:00:00 192.168.92.2    ARP request",
    ]
    assert parse_output(lines) == [Sighting(PFSENSE, "192.168.92.138", "arp")]


def test_lines_without_ethernet_header_give_nothing() -> None:
    # Zo ziet vnetsniffer-uitvoer eruit zónder /e (gemeten): geen MAC, dus niets te koppelen.
    lines = [
        "IP src 192.168.92.138  dst 199.165.136.100 TCP src port 7759 dst port 443",
        "IP src 192.168.92.138  dst 192.168.92.2    ICMP ping request - len=9 type=8",
    ]
    assert parse_output(lines, "192.168.92.0/24") == []
