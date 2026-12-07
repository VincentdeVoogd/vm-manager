"""Op welke VMnets hangen de VM's die nu draaien?

Per draaiende VM is er een ``vmware-vmx.exe``; het laatste argument van zijn opdrachtregel is
de ``.vmx`` (gemeten, WS 26.0.1)::

    ...\\x64\\vmware-vmx.exe -T querytoken ... -@ pipe=...;msgs=no C:\\...\\pfsense - two.vmx

Let op: die ``.vmx`` kan een gewone gebruiker wijzigen, en deze code draait als SYSTEM. Daarom:
- alleen processen van het echte ``vmware-vmx.exe`` uit Program Files;
- alleen bestanden die op ``.vmx`` eindigen en hoogstens ``MAX_VMX_BYTES`` groot zijn;
- alleen ``ethernetN.present/startConnected/connectionType/vnet`` gebruiken, niets anders;
- het resultaat is enkel een keuze uit VMnets die in het register (HKLM) staan. Een
  aangepaste ``.vmx`` kan de service dus hooguit laten luisteren op een bestaand VMnet.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterable
from pathlib import Path

from app.hypervisor.vmware.registry import RegistryVmnet
from app.hypervisor.vmware.vmx import adapters_from_vmx, is_encrypted, parse_vmx

log = logging.getLogger("ipsniffer")

VM_PROCESS = "vmware-vmx.exe"
MAX_VMX_BYTES = 1 << 20  # een echte .vmx is enkele KB


def vmnets_for_vmx(vmx: dict[str, str], registry: dict[str, RegistryVmnet]) -> set[str]:
    """VMnets van één VM (alleen die in het register bestaan). LAN segments: niet ondersteund."""
    if is_encrypted(vmx):  # netwerkconfig zit versleuteld in encryption.data
        return set()
    nat = sorted(v for v, info in registry.items() if info.nat)
    found: set[str] = set()
    for adapter in adapters_from_vmx(vmx):
        # Niet verbonden ("Connect at power on" uit): geen verkeer, en zo luisteren we niet
        # zomaar mee op je thuisnetwerk voor een bridged adapter die uit staat.
        if not adapter.start_connected:
            continue
        match adapter.connection_type:
            case "bridged":
                found.add("vmnet0")
            case "hostonly":
                found.add("vmnet1")
            case "nat":
                found.update(nat[:1])
            case "custom" if adapter.vnet:
                found.add(adapter.vnet)
    return {v for v in found if v == "vmnet0" or v in registry}


def read_vmx_limited(path: Path) -> dict[str, str] | None:
    if path.suffix.lower() != ".vmx":
        return None
    try:
        with path.open("rb") as f:
            data = f.read(MAX_VMX_BYTES + 1)
    except OSError:
        return None
    if len(data) > MAX_VMX_BYTES:
        return None
    return parse_vmx(data.decode("utf-8", errors="replace"))


def vmx_from_cmdline(cmdline: list[str]) -> Path | None:
    if len(cmdline) < 2 or not cmdline[-1].lower().endswith(".vmx"):
        return None
    return Path(cmdline[-1])


def _trusted_vmx_exe(exe: str, program_dirs: Iterable[Path]) -> bool:
    path = Path(exe)
    if path.name.lower() != VM_PROCESS:
        return False
    try:
        resolved = path.resolve()
    except OSError:
        return False
    return any(resolved.is_relative_to(d) for d in program_dirs)


def running_vmx_files(program_dirs: Iterable[Path]) -> list[Path]:
    import psutil

    dirs = list(program_dirs)
    paths: list[Path] = []
    for proc in psutil.process_iter(["name"]):
        if (proc.info.get("name") or "").lower() != VM_PROCESS:
            continue
        try:
            if not _trusted_vmx_exe(proc.exe(), dirs):
                continue
            vmx = vmx_from_cmdline(proc.cmdline())
        except psutil.Error:
            continue
        if vmx is not None:
            paths.append(vmx)
    return paths


def running_vm_networks(
    registry: dict[str, RegistryVmnet], program_dirs: Iterable[Path]
) -> set[str] | None:
    """VMnets van alle draaiende VM's. None = er draait geen enkele VM."""
    files = running_vmx_files(program_dirs)
    if not files:
        return None
    nets: set[str] = set()
    for path in files:
        vmx = read_vmx_limited(path)
        if vmx is None:
            log.debug("VM-config niet leesbaar: %s", os.path.basename(path))
            continue
        nets |= vmnets_for_vmx(vmx, registry)
    return nets
