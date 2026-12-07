"""vmrest.exe zelf starten als het nog niet draait (optioneel, VMM_VMREST_AUTOSTART=true).

De desktop-app zet dit aan: dan hoef je vmrest niet zelf te starten. Wat wij starten, stoppen
we ook weer bij het afsluiten.
"""

from __future__ import annotations

import asyncio
import logging
import subprocess
from pathlib import Path
from urllib.parse import urlparse

from app.hypervisor.vmware.vmrest import AuthCheck, VmrestClient

log = logging.getLogger(__name__)


async def ensure_vmrest_running(
    client: VmrestClient, vmrest_path: Path, vmrest_url: str
) -> subprocess.Popen[bytes] | None:
    # Alleen starten als er echt niets luistert. Een 401 betekent: vmrest draait al, maar
    # de gegevens kloppen (nog) niet; een tweede vmrest zou dan niet eens op de poort raken.
    if await client.check_auth() != AuthCheck.UNREACHABLE:
        return None
    if not vmrest_path.exists():
        log.warning("vmrest niet bereikbaar en %s bestaat niet", vmrest_path)
        return None
    port = str(urlparse(vmrest_url).port or 8697)
    log.info("vmrest niet bereikbaar; start %s op 127.0.0.1:%s", vmrest_path, port)
    # Argumentenlijst, nooit shell=True. vmrest 1.3 kent geen -i (bind-adres), maar luistert
    # standaard alleen op 127.0.0.1 (gecontroleerd met netstat).
    proc = subprocess.Popen(  # noqa: S603
        [str(vmrest_path), "-p", port],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        stdin=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    for _ in range(20):
        await asyncio.sleep(0.5)
        if proc.poll() is not None:
            log.warning("vmrest stopte meteen (code %s); is 'vmrest -C' gedaan?", proc.returncode)
            return None
        if await client.check_auth() != AuthCheck.UNREACHABLE:
            return proc
    log.warning("vmrest gestart maar reageert niet")
    return proc


class VmrestLauncher:
    """Start vmrest wanneer nodig (bij opstart en vanuit het instelscherm) en stopt het weer."""

    def __init__(self, client: VmrestClient, vmrest_path: Path, vmrest_url: str) -> None:
        self.client = client
        self.vmrest_path = vmrest_path
        self.vmrest_url = vmrest_url
        self._proc: subprocess.Popen[bytes] | None = None
        self._lock = asyncio.Lock()

    async def ensure(self) -> None:
        async with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return
            self._proc = await ensure_vmrest_running(self.client, self.vmrest_path, self.vmrest_url)

    def stop(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
        self._proc = None
