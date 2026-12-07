"""Tabel met waarnemingen (VMnet, MAC, IP → eerst/laatst gezien). Thread-safe.

Beperkingen, bewust:
- Alleen MAC-adressen van VMware (OUI's hieronder). Op een bridged netwerk komen ook je
  thuistoestellen voorbij; die bewaren we niet.
- Waarnemingen verlopen na ``max_age``, en de tabel heeft een maximum (een VM die ARP-pakketten
  met valse adressen spamt, kan het geheugen van de service niet opvullen).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.hypervisor.vmware.sniffer import Sighting

# 00:0c:29 automatisch (Workstation), 00:50:56 handmatig/ESXi/host-adapters,
# 00:05:69 en 00:1c:14 oudere VMware-producten.
VMWARE_OUIS = ("00:0c:29", "00:50:56", "00:05:69", "00:1c:14")
MAX_AGE = timedelta(hours=1)
MAX_ENTRIES = 1024


def is_vmware_mac(mac: str) -> bool:
    return mac.lower().startswith(VMWARE_OUIS)


@dataclass
class Entry:
    network: str
    mac: str
    ip: str
    via: str
    first_seen: datetime
    last_seen: datetime

    def to_json(self) -> dict[str, str]:
        return {
            "network": self.network,
            "mac": self.mac,
            "ip": self.ip,
            "via": self.via,
            "first_seen": self.first_seen.isoformat(),
            "last_seen": self.last_seen.isoformat(),
        }


class SightingTable:
    def __init__(self, max_age: timedelta = MAX_AGE, max_entries: int = MAX_ENTRIES) -> None:
        self.max_age = max_age
        self.max_entries = max_entries
        self._entries: dict[tuple[str, str, str], Entry] = {}
        self._lock = threading.Lock()

    def add(self, network: str, sighting: Sighting, now: datetime | None = None) -> bool:
        """Voeg toe of ververs. False als het MAC niet van VMware is."""
        if not is_vmware_mac(sighting.mac):
            return False
        now = now or datetime.now(UTC)
        key = (network, sighting.mac, sighting.ip)
        with self._lock:
            if entry := self._entries.get(key):
                entry.last_seen = now
                if sighting.via == "arp":  # ARP is de sterkste bron: onthouden
                    entry.via = "arp"
                return True
            self._expire(now)
            if len(self._entries) >= self.max_entries:
                oldest = min(self._entries, key=lambda k: self._entries[k].last_seen)
                del self._entries[oldest]
            self._entries[key] = Entry(network, sighting.mac, sighting.ip, sighting.via, now, now)
            return True

    def snapshot(self, now: datetime | None = None) -> list[Entry]:
        now = now or datetime.now(UTC)
        with self._lock:
            self._expire(now)
            entries = sorted(self._entries.values(), key=lambda e: (e.network, e.mac, e.ip))
            return [Entry(**vars(e)) for e in entries]  # kopieën: buiten de lock veilig

    def _expire(self, now: datetime) -> None:
        cutoff = now - self.max_age
        for key in [k for k, e in self._entries.items() if e.last_seen < cutoff]:
            del self._entries[key]
