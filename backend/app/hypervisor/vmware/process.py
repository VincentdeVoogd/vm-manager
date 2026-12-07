"""vmrest.exe zelf starten als het nog niet draait (optioneel, VMM_VMREST_AUTOSTART=true)."""

from __future__ import annotations

import asyncio
import logging
import subprocess
from pathlib import Path
from urllib.parse import urlparse

from app.hypervisor.vmware.vmrest import VmrestClient

log = logging.getLogger(__name__)


async def ensure_vmrest_running(
    client: VmrestClient, vmrest_path: Path, vmrest_url: str
) -> subprocess.Popen[bytes] | None:
    if await client.ping():
        return None
    if not vmrest_path.exists():
        log.warning("vmrest niet bereikbaar en %s bestaat niet", vmrest_path)
        return None
    port = str(urlparse(vmrest_url).port or 8697)
    log.info("vmrest niet bereikbaar; start %s op 127.0.0.1:%s", vmrest_path, port)
    # Argumentenlijst, nooit shell=True. Alleen op 127.0.0.1 binden.
    proc = subprocess.Popen(  # noqa: S603
        [str(vmrest_path), "-i", "127.0.0.1", "-p", port],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    for _ in range(20):
        await asyncio.sleep(0.5)
        if await client.ping():
            return proc
    log.warning("vmrest gestart maar reageert niet (credentials ingesteld met 'vmrest -C'?)")
    return proc
