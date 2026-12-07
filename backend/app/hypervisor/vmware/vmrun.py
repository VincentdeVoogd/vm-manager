"""Wrapper rond vmrun.exe (CLI van Workstation).

Altijd ``subprocess.run([...])`` met een argumentenlijst, nooit ``shell=True``: een VM-naam
met ``&`` of ``"`` kan zo nooit als commando uitgevoerd worden.
vmrun meldt fouten als ``Error: ...`` op stdout met een exitcode ≠ 0.
"""

from __future__ import annotations

import asyncio
import logging
import os
import subprocess
from pathlib import Path

from app.hypervisor.base import HypervisorError, HypervisorUnavailable

log = logging.getLogger(__name__)


class VmrunError(HypervisorError):
    """vmrun gaf een fout (bericht van vmrun zelf, zonder 'Error: ')."""


def normalize_path(path: str | Path) -> str:
    """Voor vergelijken van .vmx-paden: Windows is hoofdletterongevoelig."""
    return os.path.normcase(os.path.normpath(str(path)))


class Vmrun:
    def __init__(self, exe: Path, timeout: float = 120.0) -> None:
        self.exe = exe
        self.timeout = timeout

    def _run_sync(self, *args: str, timeout: float | None = None) -> str:
        timeout = timeout or self.timeout
        cmd = [str(self.exe), "-T", "ws", *args]
        try:
            proc = subprocess.run(  # noqa: S603 - vaste exe, argumentenlijst, geen shell
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
        except FileNotFoundError as exc:
            raise HypervisorUnavailable(f"vmrun niet gevonden op {self.exe}") from exc
        except subprocess.TimeoutExpired as exc:
            raise VmrunError(f"vmrun {args[0]} duurde langer dan {timeout:.0f}s") from exc
        output = (proc.stdout or "") + (proc.stderr or "")
        if proc.returncode != 0:
            message = output.strip().removeprefix("Error:").strip() or f"exitcode {proc.returncode}"
            log.debug("vmrun %s faalde: %s", args[0], message)
            raise VmrunError(message)
        return output

    async def run(self, *args: str, timeout: float | None = None) -> str:
        return await asyncio.to_thread(lambda: self._run_sync(*args, timeout=timeout))

    async def list_running(self) -> set[str]:
        """Genormaliseerde paden van alle draaiende VM's (werkt ook voor versleutelde VM's)."""
        output = await self.run("list")
        return {
            normalize_path(line.strip())
            for line in output.splitlines()
            if line.strip().lower().endswith(".vmx")
        }

    async def start(self, vmx: Path, *, gui: bool) -> None:
        await self.run("start", str(vmx), "gui" if gui else "nogui")

    async def stop(self, vmx: Path, *, hard: bool) -> None:
        await self.run("stop", str(vmx), "hard" if hard else "soft")

    async def suspend(self, vmx: Path) -> None:
        await self.run("suspend", str(vmx))

    async def install_tools(self, vmx: Path) -> None:
        """Koppelt de VMware Tools-cd aan de draaiende VM (de installatie zelf gebeurt
        in de gast). Werkt ook zonder Tools in de gast."""
        await self.run("installTools", str(vmx))

    async def pause(self, vmx: Path) -> None:
        await self.run("pause", str(vmx))

    async def unpause(self, vmx: Path) -> None:
        await self.run("unpause", str(vmx))

    # ---------- snapshots ----------
    # Een snapshot wordt aangeduid met zijn pad in de boom: "basis/na update".
    # Snapshots (met geheugen) en verwijderen (schijven samenvoegen) kunnen lang duren.

    SNAPSHOT_TIMEOUT = 900.0

    async def snapshot(self, vmx: Path, name: str) -> None:
        await self.run("snapshot", str(vmx), name, timeout=self.SNAPSHOT_TIMEOUT)

    async def revert_to_snapshot(self, vmx: Path, path: str) -> None:
        await self.run("revertToSnapshot", str(vmx), path, timeout=self.SNAPSHOT_TIMEOUT)

    async def delete_snapshot(self, vmx: Path, path: str, *, with_children: bool) -> None:
        args = ["deleteSnapshot", str(vmx), path]
        if with_children:
            args.append("andDeleteChildren")
        await self.run(*args, timeout=self.SNAPSHOT_TIMEOUT)

    # ---------- klonen ----------
    # Gekoppeld (linked): <1 s, deelt de schijf van de snapshot. Volledig: kopieert alle
    # schijven, dus minuten tot lang bij grote VM's.

    CLONE_TIMEOUT = 3600.0

    async def clone(
        self, vmx: Path, target: Path, *, linked: bool, snapshot: str | None, name: str
    ) -> None:
        args = ["clone", str(vmx), str(target), "linked" if linked else "full"]
        if snapshot is not None:
            args.append(f"-snapshot={snapshot}")
        args.append(f"-cloneName={name}")
        await self.run(*args, timeout=self.CLONE_TIMEOUT)
