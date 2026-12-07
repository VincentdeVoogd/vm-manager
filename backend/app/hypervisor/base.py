"""Abstracte hypervisor-backend (Strategy-patroon).

Routers kennen alleen deze klasse. Implementaties: VMwareBackend (echt) en FakeBackend
(tests/ontwikkeling). Later kan bv. een HyperVBackend erbij zonder de routers te wijzigen.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod

from app.models import HostInfo, Network, PowerAction, VMDetail, VMSummary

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


class ActionNotAllowed(HypervisorError):
    """Actie past niet bij de huidige toestand, bv. starten terwijl de VM aan staat (→ 409)."""


class ActionFailed(HypervisorError):
    """VMware weigerde de actie, bv. netjes afsluiten zonder VMware Tools (→ 409)."""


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
    async def list_networks(self) -> list[Network]: ...

    @abstractmethod
    async def get_host_info(self) -> HostInfo: ...

    async def close(self) -> None:  # noqa: B027 - optioneel om te overschrijven
        """Resources vrijgeven (HTTP-clients e.d.)."""
