"""Alles samen: VMnets bewaken, tabel bijhouden, pipe bedienen. Zonder Windows-service-code,
zodat het ook in een console (voor testen) of in tests kan draaien."""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from app.hypervisor.vmware.registry import RegistryVmnet, read_vmnets
from app.hypervisor.vmware.sniffer import PROTOCOL_VERSION
from ipsniffer.runner import Popen, Supervisor, Watch, default_popen, networks_to_watch
from ipsniffer.table import SightingTable
from ipsniffer.vm_networks import running_vm_networks

log = logging.getLogger("ipsniffer")

WORKSTATION_KEY = r"SOFTWARE\VMware, Inc.\VMware Workstation"
ACTIVITY_INTERVAL = 10.0  # hoe vaak we kijken welke VM's draaien

VmNetworks = Callable[[dict[str, RegistryVmnet]], set[str] | None]


def program_files_dirs() -> list[Path]:
    dirs = [os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)")]
    return [Path(d).resolve() for d in dirs if d]


def find_vnetsniffer() -> Path:
    """vnetsniffer.exe uit de installatiemap van Workstation (register, HKLM).

    Alleen als die in Program Files staat: daar kan een gewone gebruiker het bestand niet
    vervangen. Anders zou de service (als administrator) een programma van de gebruiker
    starten.
    """
    if sys.platform != "win32":
        raise RuntimeError("Alleen op Windows")
    import winreg

    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, WORKSTATION_KEY) as key:
        install_path, _ = winreg.QueryValueEx(key, "InstallPath")
    exe = (Path(install_path) / "vnetsniffer.exe").resolve()
    if not exe.is_file():
        raise RuntimeError(f"vnetsniffer.exe niet gevonden: {exe}")
    if not any(exe.is_relative_to(d) for d in program_files_dirs()):
        raise RuntimeError(f"vnetsniffer.exe staat niet in Program Files: {exe}")
    return exe


class SnifferCore:
    def __init__(
        self,
        exe: Path,
        read_registry: Callable[[], dict[str, RegistryVmnet]] = read_vmnets,
        popen: Popen = default_popen,
        table: SightingTable | None = None,
        vm_networks: VmNetworks | None = None,
    ) -> None:
        self.table = table or SightingTable()
        self.supervisor = Supervisor(exe, self.table, popen)
        self.read_registry = read_registry
        self.vm_networks: VmNetworks = vm_networks or (
            lambda reg: running_vm_networks(reg, program_files_dirs())
        )
        self.active = False
        self.watching: Watch = {}

    def payload(self) -> bytes:
        now = datetime.now(UTC)
        data = {
            "version": PROTOCOL_VERSION,
            "generated": now.isoformat(),
            "active": self.active,
            "networks": self.supervisor.status(),
            "sightings": [e.to_json() for e in self.table.snapshot(now)],
        }
        return json.dumps(data, separators=(",", ":")).encode("utf-8")

    def step(self, first: bool = False) -> bool:
        """Eén ronde: welke VM's draaien en op welke VMnets hangen ze? Alleen bij een
        wijziging de sniffers bijwerken. Geen VM = geen vnetsniffer. True = bijgewerkt."""
        try:
            reg = self.read_registry()
            nets = self.vm_networks(reg)
        except Exception:
            log.exception("Kan niet nagaan welke VM's draaien")
            return False
        active = nets is not None
        wanted = networks_to_watch(reg, nets or ())
        if not first and active == self.active and wanted == self.watching:
            return False
        if wanted != self.watching or first:
            log.info(
                "VM-netwerken: %s",
                ", ".join(v.replace("vmnet", "VMnet") for v in wanted) or "geen (wachten)",
            )
        self.active, self.watching = active, wanted
        self.supervisor.sync(wanted)
        return True

    def run(self, stop: threading.Event, user_sid: str, server_sid: str = "SY") -> None:
        from ipsniffer.pipe import PipeServer  # pywin32: alleen hier nodig

        pipe = PipeServer(user_sid, self.payload, server_sid=server_sid)
        pipe_thread = threading.Thread(target=pipe.serve_forever, name="pipe", daemon=True)
        pipe_thread.start()
        try:
            first = True
            while True:
                self.step(first)
                first = False
                if stop.wait(ACTIVITY_INTERVAL):
                    break
        finally:
            pipe.stop()
            self.supervisor.stop()
            pipe_thread.join(timeout=5)
