"""Snapshots van een VM lezen uit het .vmsd-bestand (alleen lezen).

vmrun geeft alleen namen; het .vmsd-bestand naast de .vmx bevat ook id, ouder, datum,
beschrijving en welke snapshot "huidig" is. Wijzigen doen we altijd via vmrun.

Formaat (gemeten met Workstation 26.0.1)::

    snapshot.current = "2"
    snapshot0.uid = "1"
    snapshot0.displayName = "basis"
    snapshot0.createTimeHigh = "418317"      # samen: microseconden sinds 1970 (UTC)
    snapshot0.createTimeLow = "9727168"      # low kan negatief zijn (signed 32-bit)
    snapshot1.parent = "1"
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.hypervisor.vmware.vmx import parse_vmx

_SNAP_RE = re.compile(r"^snapshot(\d+)\.uid$")
# vmrun gebruikt "/" als scheiding in een snapshotpad, dus geen "/" in een naam.
PATH_SEPARATOR = "/"


@dataclass(frozen=True)
class VmsdSnapshot:
    uid: str
    name: str
    description: str | None
    created: datetime | None
    parent_uid: str | None


@dataclass(frozen=True)
class VmsdInfo:
    snapshots: list[VmsdSnapshot]  # in volgorde van het bestand (= aanmaakvolgorde)
    current_uid: str | None

    def by_uid(self, uid: str) -> VmsdSnapshot | None:
        return next((s for s in self.snapshots if s.uid == uid), None)

    def children_of(self, uid: str) -> list[VmsdSnapshot]:
        return [s for s in self.snapshots if s.parent_uid == uid]

    def vmrun_path(self, uid: str) -> str | None:
        """Pad zoals vmrun het verwacht ("basis/na update"). None als een naam in de keten
        een "/" bevat (vmrun kan die snapshot dan niet eenduidig vinden) of de keten stuk is."""
        names: list[str] = []
        seen: set[str] = set()
        current = self.by_uid(uid)
        while current is not None:
            if current.uid in seen or PATH_SEPARATOR in current.name:
                return None
            seen.add(current.uid)
            names.append(current.name)
            if current.parent_uid is None:
                return PATH_SEPARATOR.join(reversed(names))
            current = self.by_uid(current.parent_uid)
        return None


def _created(high: str | None, low: str | None) -> datetime | None:
    try:
        micros = (int(high or "") << 32) | (int(low or "") & 0xFFFFFFFF)
        return datetime.fromtimestamp(micros / 1_000_000, tz=UTC)
    except (ValueError, OverflowError, OSError):
        return None


def parse_vmsd(text: str) -> VmsdInfo:
    data = parse_vmx(text)  # zelfde key = "value"-formaat; sleutels in kleine letters
    indexes = sorted(int(m.group(1)) for k in data if (m := _SNAP_RE.match(k)))
    snapshots = []
    for n in indexes:
        p = f"snapshot{n}."
        uid = data[p + "uid"]
        snapshots.append(
            VmsdSnapshot(
                uid=uid,
                name=data.get(p + "displayname", f"Snapshot {uid}"),
                description=data.get(p + "description") or None,
                created=_created(data.get(p + "createtimehigh"), data.get(p + "createtimelow")),
                parent_uid=data.get(p + "parent") or None,
            )
        )
    current = data.get("snapshot.current")
    uids = {s.uid for s in snapshots}
    return VmsdInfo(snapshots=snapshots, current_uid=current if current in uids else None)


def vmsd_path(vmx: Path) -> Path:
    return vmx.with_suffix(".vmsd")


def read_vmsd(vmx: Path) -> VmsdInfo:
    path = vmsd_path(vmx)
    if not path.is_file():
        return VmsdInfo(snapshots=[], current_uid=None)
    return parse_vmsd(path.read_text(encoding="utf-8", errors="replace"))
