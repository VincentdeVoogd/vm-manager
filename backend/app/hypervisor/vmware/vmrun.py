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

    def _run_sync(self, *args: str) -> str:
        cmd = [str(self.exe), "-T", "ws", *args]
        try:
            proc = subprocess.run(  # noqa: S603 - vaste exe, argumentenlijst, geen shell
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=self.timeout,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                check=False,
            )
        except FileNotFoundError as exc:
            raise HypervisorUnavailable(f"vmrun niet gevonden op {self.exe}") from exc
        except subprocess.TimeoutExpired as exc:
            raise VmrunError(f"vmrun {args[0]} duurde langer dan {self.timeout:.0f}s") from exc
        output = (proc.stdout or "") + (proc.stderr or "")
        if proc.returncode != 0:
            message = output.strip().removeprefix("Error:").strip() or f"exitcode {proc.returncode}"
            log.debug("vmrun %s faalde: %s", args[0], message)
            raise VmrunError(message)
        return output

    async def run(self, *args: str) -> str:
        return await asyncio.to_thread(self._run_sync, *args)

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

    async def pause(self, vmx: Path) -> None:
        await self.run("pause", str(vmx))

    async def unpause(self, vmx: Path) -> None:
        await self.run("unpause", str(vmx))
