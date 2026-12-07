"""Named pipe-server: geeft bij elke verbinding één JSON-momentopname en sluit.

Beveiliging:
- DACL: SYSTEM volledige toegang, de toegelaten gebruiker alleen **lezen**. Niemand anders.
- ``PIPE_ACCESS_OUTBOUND``: de service leest nooit iets van de client (geen opdrachten).
- ``PIPE_REJECT_REMOTE_CLIENTS``: niet bereikbaar via het netwerk (SMB).
- ``FILE_FLAG_FIRST_PIPE_INSTANCE`` + altijd een wachtende instantie open houden: een ander
  programma kan de naam niet vóór ons inpikken en zich als service voordoen
  ("pipe squatting"). De backend controleert daarnaast welk programma de server is.
"""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable

import pywintypes
import win32file
import win32pipe
import win32security

from app.hypervisor.vmware.sniffer import PIPE_NAME

log = logging.getLogger("ipsniffer")

MAX_INSTANCES = 4
OUT_BUFFER = 1 << 20
ERROR_ACCESS_DENIED = 5
ERROR_PIPE_BUSY = 231
ERROR_PIPE_CONNECTED = 535
FILE_FLAG_FIRST_PIPE_INSTANCE = 0x00080000  # ontbreekt in pywin32
# Alleen een gewone (lokale of domein-)gebruikers-SID; voorkomt SDDL-injectie.
_USER_SID_RE = re.compile(r"^S-1-5-21(-\d{1,10}){4}$")


def pipe_sddl(user_sid: str, server_sid: str = "SY") -> str:
    """DACL van de pipe. ``server_sid`` (standaard SYSTEM) moet zelf alles mogen, ook extra
    instanties aanmaken; de gebruiker mag alleen lezen. Alleen in tests is dat dezelfde."""
    for sid in (user_sid, server_sid):
        if sid != "SY" and not _USER_SID_RE.match(sid):
            raise ValueError(f"Ongeldige gebruikers-SID: {sid!r}")
    if user_sid == "SY":
        raise ValueError("De lezer moet een gewone gebruiker zijn")
    # D:P = beschermde DACL (niets erven). GA = alles, GR = lezen.
    return f"D:P(A;;GA;;;{server_sid})(A;;GR;;;{user_sid})"


class PipeServer:
    def __init__(
        self,
        user_sid: str,
        payload: Callable[[], bytes],
        name: str = PIPE_NAME,
        server_sid: str = "SY",
    ) -> None:
        self.name = name
        self.payload = payload
        sd = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
            pipe_sddl(user_sid, server_sid), win32security.SDDL_REVISION_1
        )
        self._sa = win32security.SECURITY_ATTRIBUTES()
        self._sa.SECURITY_DESCRIPTOR = sd
        self._sa.bInheritHandle = False
        self._stop = threading.Event()
        self._first = True
        self.ready = threading.Event()  # gezet zodra de pipe bestaat

    def _create(self) -> object:
        """Nieuwe instantie; wacht als alle instanties bezig zijn."""
        while not self._stop.is_set():
            flags = win32pipe.PIPE_ACCESS_OUTBOUND
            if self._first:
                flags |= FILE_FLAG_FIRST_PIPE_INSTANCE
            try:
                handle = win32pipe.CreateNamedPipe(
                    self.name,
                    flags,
                    win32pipe.PIPE_TYPE_BYTE
                    | win32pipe.PIPE_WAIT
                    | win32pipe.PIPE_REJECT_REMOTE_CLIENTS,
                    MAX_INSTANCES,
                    OUT_BUFFER,
                    0,
                    0,
                    self._sa,
                )
            except pywintypes.error as e:
                if e.winerror == ERROR_PIPE_BUSY:
                    self._stop.wait(0.2)
                    continue
                if self._first and e.winerror == ERROR_ACCESS_DENIED:
                    log.error(
                        "Pipe %s bestaat al (ander programma?). Opnieuw over 30 s.", self.name
                    )
                    self._stop.wait(30)
                    continue
                raise
            self._first = False
            self.ready.set()
            return handle
        raise InterruptedError

    def serve_forever(self) -> None:
        try:
            pending = self._create()
        except InterruptedError:
            return
        while not self._stop.is_set():
            try:
                win32pipe.ConnectNamedPipe(pending, None)
            except pywintypes.error as e:
                if e.winerror != ERROR_PIPE_CONNECTED:
                    log.warning("ConnectNamedPipe: %s", e)
                    pending.Close()
                    try:
                        pending = self._create()
                    except InterruptedError:
                        return
                    continue
            if self._stop.is_set():
                pending.Close()
                return
            # Eerst een nieuwe wachtende instantie, dan pas deze afhandelen: zo is de naam
            # nooit even vrij.
            connected = pending
            try:
                pending = self._create()
            except InterruptedError:
                connected.Close()
                return
            threading.Thread(target=self._answer, args=(connected,), daemon=True).start()

    def _answer(self, handle: object) -> None:
        try:
            win32file.WriteFile(handle, self.payload())
            win32file.FlushFileBuffers(handle)
            win32pipe.DisconnectNamedPipe(handle)
        except pywintypes.error as e:
            log.debug("Client weg: %s", e)
        finally:
            handle.Close()

    def stop(self) -> None:
        self._stop.set()
        # ConnectNamedPipe blokkeert: even zelf verbinden om de lus wakker te maken.
        try:
            h = win32file.CreateFile(
                self.name, win32file.GENERIC_READ, 0, None, win32file.OPEN_EXISTING, 0, None
            )
            h.Close()
        except pywintypes.error:
            pass
