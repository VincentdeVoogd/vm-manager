"""Uitvoer van VMware's ``vnetsniffer.exe`` omzetten naar MAC → IP-waarnemingen.

vnetsniffer (in de map van Workstation) luistert passief mee op één VMnet en schrijft per
pakket een regel. Het heeft **administratorrechten** nodig; de backend start het dus nooit
zelf. Een aparte helper met beperkte taak doet dat (zie README) en geeft enkel de
waarnemingen door, nooit de pakketten zelf.

Gemeten regelvormen (Workstation 26.0.1)::

    len   43 src <mac> dst <mac> IP src 192.168.92.138  dst 192.168.92.2    ICMP ping ...
      <mac> 08 00 4d d2 ...                     (hexdump bij /e: negeren)
    len   42 src <mac> dst ff:..:ff ARP sender <mac> 192.168.92.1    target <mac> <ip> ...

Regels om géén verkeerde koppeling te maken:
- **ARP** ``sender <mac> <ip>``: betrouwbaar (een toestel meldt zijn eigen adres).
  Behalve ``0.0.0.0`` (ARP-probe vóór DHCP).
- **IP** ``src <mac> ... IP src <ip>``: alleen als het IP in het subnet van dit VMnet ligt.
  Verkeer van buitenaf komt binnen met het MAC van de router, met een IP van elders.
  Zonder bekend subnet vertrouwen we enkel ARP.
- Nooit broadcast, multicast, loopback, link-local of ``0.0.0.0``; geen afgebroken regels.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable
from dataclasses import dataclass

_MAC = r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}"
_IP = r"\d{1,3}(?:\.\d{1,3}){3}"

_HEAD = rf"^len\s+\d+\s+src\s+({_MAC})\s+dst\s+{_MAC}\s+"
_IP_LINE = re.compile(rf"{_HEAD}IP\s+src\s+({_IP})\s+dst\s+{_IP}\s", re.IGNORECASE)
_ARP_LINE = re.compile(rf"{_HEAD}ARP\s+sender\s+({_MAC})\s+({_IP})\s+target\s", re.IGNORECASE)


@dataclass(frozen=True)
class Sighting:
    """Eén waarneming: dit MAC gebruikte dit IP (bron: ``arp`` of ``ip``)."""

    mac: str
    ip: str
    via: str


def _usable(ip: str, subnet: ipaddress.IPv4Network | None) -> ipaddress.IPv4Address | None:
    try:
        addr = ipaddress.IPv4Address(ip)
    except ipaddress.AddressValueError:
        return None
    if (
        addr.is_unspecified
        or addr.is_multicast
        or addr.is_loopback
        or addr.is_link_local
        or addr == ipaddress.IPv4Address("255.255.255.255")
    ):
        return None
    if subnet is not None and (
        addr not in subnet or addr in (subnet.network_address, subnet.broadcast_address)
    ):
        return None
    return addr


def parse_line(line: str, subnet: ipaddress.IPv4Network | None = None) -> Sighting | None:
    """Een regel vnetsniffer-uitvoer → waarneming, of None (hexdump, ander protocol...)."""
    text = line.strip() + " "
    if m := _ARP_LINE.match(text):
        _, mac, ip = m.groups()
        mac = mac.lower()
        if _usable(ip, subnet) and mac != "00:00:00:00:00:00":
            return Sighting(mac=mac, ip=ip, via="arp")
        return None
    if subnet is not None and (m := _IP_LINE.match(text)):
        mac, ip = m.groups()
        if _usable(ip, subnet):
            return Sighting(mac=mac.lower(), ip=ip, via="ip")
    return None


def parse_output(
    lines: Iterable[str], subnet: str | ipaddress.IPv4Network | None = None
) -> list[Sighting]:
    """Alle bruikbare waarnemingen, zonder dubbels, in volgorde van eerste keer gezien."""
    net = ipaddress.IPv4Network(subnet, strict=False) if isinstance(subnet, str) else subnet
    seen: dict[tuple[str, str], Sighting] = {}
    for line in lines:
        sighting = parse_line(line, net)
        if sighting is not None:
            seen.setdefault((sighting.mac, sighting.ip), sighting)
    return list(seen.values())


# --- Afspraken tussen de IP-sniffer-service en de backend ---------------------------------

SERVICE_NAME = "VMManagerIpSniffer"
PIPE_NAME = r"\\.\pipe\vm-manager-ipsniffer"
PROTOCOL_VERSION = 1
# Waar install-ipsniffer.ps1 de service zet. De backend controleert dat de pipe echt van een
# programma uit deze map komt (alleen administrators kunnen daar schrijven).
INSTALL_DIR_NAME = r"VM Manager\ipsniffer"
EXE_NAME = "vmm-ipsniffer.exe"
