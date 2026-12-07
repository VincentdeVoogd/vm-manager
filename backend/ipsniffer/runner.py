"""vnetsniffer per VMnet starten, uitvoer inlezen, en opnieuw starten als het stopt.

Welke VMnets: alleen die waar een draaiende VM aan hangt (zie vm_networks.py), en alleen als
ze in het register staan (``HKLM``, alleen door administrators te wijzigen). VMnet0 (bridged)
heeft geen subnet: daar tellen alleen ARP-meldingen.
"""

from __future__ import annotations

import contextlib
import ipaddress
import logging
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Protocol

from app.hypervisor.vmware.registry import RegistryVmnet
from app.hypervisor.vmware.sniffer import parse_line
from ipsniffer.table import SightingTable

log = logging.getLogger("ipsniffer")

BACKOFF_START = 5.0
BACKOFF_MAX = 300.0
STABLE_AFTER = 60.0  # liep het langer dan dit, dan was het geen startfout: backoff resetten


class Process(Protocol):
    stdout: IO[bytes] | None

    def wait(self, timeout: float | None = None) -> int: ...
    def terminate(self) -> None: ...
    def kill(self) -> None: ...


Popen = Callable[[list[str]], Process]


def default_popen(args: list[str]) -> Process:
    """In een onzichtbare console (elke regel meteen, zie conpty.py)."""
    from ipsniffer.conpty import ConptyProcess

    return ConptyProcess(args)


def pipe_popen(args: list[str]) -> Process:
    """Gewone pipe. Let op: vnetsniffer buffert dan in blokken (stille netwerken: vertraging)."""
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
    return subprocess.Popen(  # noqa: S603 - vaste exe uit Program Files, args als lijst
        args,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        creationflags=flags,
    )


def sniffer_args(exe: Path, vmnet: str) -> list[str]:
    # /e: ook de Ethernet-header (len, src-MAC, dst-MAC). Zonder /e staan er geen MAC's in
    # de IP-regels en is er niets te koppelen (gemeten, WS 26.0.1).
    return [str(exe), "/e", vmnet.replace("vmnet", "VMnet")]


Watch = dict[str, ipaddress.IPv4Network | None]


def networks_to_watch(reg: dict[str, RegistryVmnet], vmnets: Iterable[str]) -> Watch:
    """Gevraagde VMnets → {vmnet: subnet}. Alleen VMnet0 of VMnets uit het register."""
    watch: Watch = {}
    for vmnet in sorted(set(vmnets)):
        if vmnet == "vmnet0":
            watch[vmnet] = None
        elif vmnet in reg:
            watch[vmnet] = reg[vmnet].subnet
    return watch


@dataclass
class NetworkStatus:
    subnet: str | None
    running: bool = False
    starts: int = 0
    lines: int = 0
    last_exit: int | None = None

    def to_json(self) -> dict[str, object]:
        return {
            "subnet": self.subnet,
            "running": self.running,
            "starts": self.starts,
            "lines": self.lines,
            "last_exit": self.last_exit,
        }


@dataclass
class NetworkSniffer:
    """Eén VMnet: een thread die vnetsniffer start en de regels verwerkt."""

    vmnet: str
    subnet: ipaddress.IPv4Network | None
    exe: Path
    table: SightingTable
    popen: Popen = default_popen
    sleep: Callable[[float], bool] | None = None  # voor tests; standaard: stop-event
    status: NetworkStatus = field(init=False)
    _stop: threading.Event = field(default_factory=threading.Event, init=False)
    _proc: Process | None = field(default=None, init=False)
    _thread: threading.Thread | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        self.status = NetworkStatus(subnet=str(self.subnet) if self.subnet else None)

    def args(self) -> list[str]:
        return sniffer_args(self.exe, self.vmnet)

    def start(self) -> None:
        self._thread = threading.Thread(target=self.run, name=f"sniff-{self.vmnet}", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if (proc := self._proc) is not None:
            with contextlib.suppress(OSError):
                proc.terminate()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def _wait(self, seconds: float) -> bool:
        """Wacht; True als we moeten stoppen."""
        if self.sleep is not None:
            return self.sleep(seconds) or self._stop.is_set()
        return self._stop.wait(seconds)

    def run(self) -> None:
        backoff = BACKOFF_START
        while not self._stop.is_set():
            started = time.monotonic()
            self.run_once()
            if self._stop.is_set():
                break
            backoff = BACKOFF_START if time.monotonic() - started > STABLE_AFTER else backoff
            log.info(
                "%s: vnetsniffer stopte (code %s), opnieuw over %.0f s",
                self.vmnet,
                self.status.last_exit,
                backoff,
            )
            if self._wait(backoff):
                break
            backoff = min(backoff * 2, BACKOFF_MAX)

    def run_once(self) -> None:
        try:
            proc = self._proc = self.popen(self.args())
        except OSError as e:
            log.warning("%s: vnetsniffer starten mislukt: %s", self.vmnet, e)
            self.status.last_exit = None
            return
        self.status.starts += 1
        self.status.running = True
        try:
            assert proc.stdout is not None
            for raw in proc.stdout:
                self.status.lines += 1
                line = raw.decode("ascii", errors="replace")
                if (sighting := parse_line(line, self.subnet)) is not None:
                    self.table.add(self.vmnet, sighting)
        finally:
            self.status.running = False
            try:
                self.status.last_exit = proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                self.status.last_exit = proc.wait(timeout=5)
            self._proc = None


class Supervisor:
    """Houdt één NetworkSniffer per te bewaken VMnet in leven."""

    def __init__(self, exe: Path, table: SightingTable, popen: Popen = default_popen) -> None:
        self.exe = exe
        self.table = table
        self.popen = popen
        self.sniffers: dict[str, NetworkSniffer] = {}
        self._lock = threading.Lock()

    def sync(self, wanted: Watch) -> None:
        """Start/stop sniffers tot precies ``wanted`` draait (leeg = alles stoppen)."""
        with self._lock:
            for vmnet in list(self.sniffers):
                s = self.sniffers[vmnet]
                if vmnet not in wanted or wanted[vmnet] != s.subnet:
                    s.stop()
                    del self.sniffers[vmnet]
            for vmnet, subnet in wanted.items():
                if vmnet not in self.sniffers:
                    s = NetworkSniffer(vmnet, subnet, self.exe, self.table, self.popen)
                    self.sniffers[vmnet] = s
                    s.start()

    def stop(self) -> None:
        with self._lock:
            for s in self.sniffers.values():
                s.stop()
            self.sniffers.clear()

    def status(self) -> dict[str, dict[str, object]]:
        with self._lock:
            return {v: s.status.to_json() for v, s in sorted(self.sniffers.items())}
