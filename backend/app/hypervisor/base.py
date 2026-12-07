"""Abstracte hypervisor-backend (Strategy-patroon).

Routers kennen alleen deze klasse. Implementaties: VMwareBackend (echt) en FakeBackend
(tests/ontwikkeling). Later kan bv. een HyperVBackend erbij zonder de routers te wijzigen.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass

from app.models import (
    CloneType,
    ConsoleInfo,
    HostInfo,
    Network,
    PowerAction,
    SetupStatus,
    SnapshotList,
    VMDetail,
    VMSettings,
    VMSummary,
)

# vmrest-id's zijn alfanumeriek; we accepteren niets anders (geen paden, geen trucs).
VM_ID_PATTERN = r"^[A-Za-z0-9]{1,64}$"
_VM_ID_RE = re.compile(VM_ID_PATTERN)


def is_valid_vm_id(vm_id: str) -> bool:
    return bool(_VM_ID_RE.fullmatch(vm_id))


class HypervisorError(Exception):
    """Algemene fout van de hypervisor (→ HTTP 502)."""


class HypervisorUnavailable(HypervisorError):
    """Hypervisor-API niet bereikbaar of credentials fout (→ HTTP 502)."""


class VMNotFound(HypervisorError):
    """Onbekende VM (→ HTTP 404)."""

    def __init__(self, vm_id: str) -> None:
        super().__init__(f"VM '{vm_id}' niet gevonden")
        self.vm_id = vm_id


class SnapshotNotFound(HypervisorError):
    """Onbekende snapshot (→ HTTP 404)."""

    def __init__(self, snapshot_id: str) -> None:
        super().__init__(f"Snapshot '{snapshot_id}' niet gevonden")


class ActionNotAllowed(HypervisorError):
    """Actie past niet bij de huidige toestand, bv. starten terwijl de VM aan staat (→ 409)."""


class ActionFailed(HypervisorError):
    """VMware weigerde de actie, bv. netjes afsluiten zonder VMware Tools (→ 409)."""


@dataclass(frozen=True)
class ConsoleTarget:
    host: str  # altijd een loopback-adres
    port: int
    password: str | None


class HypervisorBackend(ABC):
    name: str

    @abstractmethod
    async def list_vms(self) -> list[VMSummary]: ...

    @abstractmethod
    async def get_vm(self, vm_id: str) -> VMDetail: ...

    @abstractmethod
    async def power(self, vm_id: str, action: PowerAction, *, gui: bool = False) -> VMSummary:
        """Voer een power-actie uit en geef de nieuwe toestand terug."""

    @abstractmethod
    async def enable_console(self, vm_id: str) -> ConsoleInfo:
        """VNC aanzetten (alleen als de VM uit staat; schrijft de .vmx met backup)."""

    @abstractmethod
    async def disable_console(self, vm_id: str) -> ConsoleInfo:
        """VNC uitzetten (alleen als de VM uit staat)."""

    @abstractmethod
    async def console_target(self, vm_id: str) -> ConsoleTarget:
        """Waar de VNC-server van een draaiende VM luistert, voor de WebSocket-proxy."""

    @abstractmethod
    async def list_snapshots(self, vm_id: str) -> SnapshotList: ...

    @abstractmethod
    async def create_snapshot(self, vm_id: str, name: str) -> SnapshotList: ...

    @abstractmethod
    async def revert_snapshot(self, vm_id: str, snapshot_id: str) -> SnapshotList:
        """Terug naar een snapshot; de huidige toestand gaat verloren."""

    @abstractmethod
    async def delete_snapshot(
        self, vm_id: str, snapshot_id: str, *, with_children: bool = False
    ) -> SnapshotList:
        """Snapshot verwijderen. Zonder with_children blijven onderliggende snapshots
        bestaan (VMware voegt de schijfwijzigingen samen)."""

    @abstractmethod
    async def clone_vm(
        self, vm_id: str, name: str, clone_type: CloneType, snapshot_id: str | None
    ) -> VMDetail:
        """Kloon maken (gekoppeld vanaf een snapshot, of volledig) en registreren.
        De kloon krijgt een eigen VNC-poort en -wachtwoord als de console aan stond."""

    @abstractmethod
    async def set_template(self, vm_id: str, template: bool) -> VMDetail:
        """Template-modus aan/uit (alleen als de VM uit staat; schrijft de .vmx met backup)."""

    @abstractmethod
    async def delete_vm(self, vm_id: str) -> None:
        """VM met al zijn bestanden verwijderen. Voorwaarden: uit, geen template, niet
        versleuteld, en geen gekoppelde klonen die hem nodig hebben."""

    async def get_settings(self, vm_id: str) -> VMSettings:
        """CPU, geheugen, netwerkadapters en ISO van een VM."""
        raise ActionNotAllowed("Instellingen lezen kan niet met deze backend")

    async def update_settings(self, vm_id: str, settings: VMSettings) -> VMDetail:
        """Instellingen wijzigen: alleen als de VM uit staat, met backup van de .vmx."""
        raise ActionNotAllowed("Instellingen wijzigen kan niet met deze backend")

    async def mount_tools(self, vm_id: str) -> None:
        """De installatie-cd van VMware Tools in de draaiende VM steken (vooral voor
        Windows-gasten; Linux gebruikt open-vm-tools uit de eigen pakketten)."""
        raise ActionNotAllowed("VMware Tools koppelen kan niet met deze backend")

    @abstractmethod
    async def list_networks(self) -> list[Network]: ...

    @abstractmethod
    async def get_host_info(self) -> HostInfo: ...

    async def setup_status(self) -> SetupStatus:
        """Klaar om te werken? Standaard ja (bv. FakeBackend)."""
        return SetupStatus(ready=True, hypervisor=self.name)

    async def configure_vmrest(self, user: str, password: str) -> SetupStatus:
        """Gegevens voor de hypervisor-API instellen (alleen VMware)."""
        raise ActionNotAllowed("Deze backend heeft geen instellingen nodig")

    async def warmup(self) -> None:  # noqa: B027 - optioneel om te overschrijven
        """Na het opstarten op de achtergrond trage gegevens alvast ophalen."""

    async def close(self) -> None:  # noqa: B027 - optioneel om te overschrijven
        """Resources vrijgeven (HTTP-clients e.d.)."""
