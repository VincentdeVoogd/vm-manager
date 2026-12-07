"""Client voor de IP-sniffer-service (named pipe, alleen lezen).

De backend draait zonder administratorrechten en start vnetsniffer nooit zelf. Hij leest
enkel de tabel van de service. Is de service niet geïnstalleerd of gestopt, dan werkt alles
gewoon verder, zonder die IP-bron.

Tegen een nep-service (een ander programma dat de pipe-naam inpikt) controleren we welk
programma de pipe aanbiedt: dat moet het geïnstalleerde exe in Program Files zijn.
"""

from __future__ import annotations

import asyncio
import ctypes
import logging
import os
import sys
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, ValidationError

from app.hypervisor.vmware.sniffer import (
    EXE_NAME,
    INSTALL_DIR_NAME,
    PIPE_NAME,
    PROTOCOL_VERSION,
    SERVICE_NAME,
)
from app.models import IpSnifferInfo
from app.models import IpSnifferState as SnifferState

log = logging.getLogger(__name__)

MAX_PAYLOAD = 4 << 20
READ_TIMEOUT = 3.0
CACHE_SECONDS = 2.0


class SnifferError(Exception):
    """De pipe bestaat, maar er ging iets mis (of het is niet onze service)."""


class SnifferNetwork(BaseModel):
    subnet: str | None = None
    running: bool = False
    starts: int = 0
    lines: int = 0
    last_exit: int | None = None


class SnifferSighting(BaseModel):
    network: str
    mac: str
    ip: str
    via: str
    first_seen: datetime
    last_seen: datetime


class SnifferSnapshot(BaseModel):
    version: int
    generated: datetime
    active: bool = True  # False: geen VM aan, sniffers gestopt
    networks: dict[str, SnifferNetwork] = {}
    sightings: list[SnifferSighting] = []


class SnifferReading(BaseModel):
    state: SnifferState
    detail: str | None = None
    snapshot: SnifferSnapshot | None = None

    def sightings(self) -> list[SnifferSighting]:
        return self.snapshot.sightings if self.snapshot else []

    def info(self) -> IpSnifferInfo:
        snap = self.snapshot
        return IpSnifferInfo(
            state=self.state,
            detail=self.detail,
            active=snap.active if snap else False,
            networks=[n for n, s in snap.networks.items() if s.running] if snap else [],
            sightings=len(snap.sightings) if snap else 0,
        )


def expected_server_exe() -> Path | None:
    base = os.environ.get("PROGRAMFILES")
    return Path(base) / INSTALL_DIR_NAME / EXE_NAME if base else None


# --- Win32 via ctypes (geen pywin32 nodig in de backend) -----------------------------------

_GENERIC_READ = 0x80000000
_OPEN_EXISTING = 3
_ERROR_FILE_NOT_FOUND = 2
_ERROR_BROKEN_PIPE = 109
_ERROR_PIPE_NOT_CONNECTED = 233  # server verbrak na FlushFileBuffers: alles gelezen
_ERROR_PIPE_BUSY = 231
_ERROR_MORE_DATA = 234
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_SC_MANAGER_CONNECT = 0x0001
_SERVICE_QUERY_CONFIG = 0x0001
_SERVICE_QUERY_STATUS = 0x0004


def _kernel32() -> ctypes.WinDLL:  # type: ignore[name-defined]
    import ctypes.wintypes as w

    k = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    k.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]
    k.CreateFileW.restype = w.HANDLE
    k.ReadFile.argtypes = [w.HANDLE, w.LPVOID, w.DWORD, ctypes.POINTER(w.DWORD), w.LPVOID]
    k.ReadFile.restype = w.BOOL
    k.CloseHandle.argtypes = [w.HANDLE]
    k.WaitNamedPipeW.argtypes = [w.LPCWSTR, w.DWORD]
    k.GetNamedPipeServerProcessId.argtypes = [w.HANDLE, ctypes.POINTER(w.ULONG)]
    k.GetNamedPipeServerProcessId.restype = w.BOOL
    k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    k.OpenProcess.restype = w.HANDLE
    k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
    k.QueryFullProcessImageNameW.restype = w.BOOL
    return k


_INVALID_HANDLE = ctypes.c_void_p(-1).value


def _server_pid(k: ctypes.WinDLL, handle: int) -> int:  # type: ignore[name-defined]
    import ctypes.wintypes as w

    pid = w.ULONG()
    if not k.GetNamedPipeServerProcessId(handle, ctypes.byref(pid)):
        raise SnifferError("Kan het serverproces van de pipe niet bepalen")
    return pid.value


def _server_image(k: ctypes.WinDLL, handle: int) -> Path:  # type: ignore[name-defined]
    """Pad van het programma achter de pipe. Lukt alleen voor processen van jezelf: een
    SYSTEM-proces mag een gewone gebruiker niet openen (daarvoor: ``_service_info``)."""
    import ctypes.wintypes as w

    proc = k.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, _server_pid(k, handle))
    if not proc:
        raise SnifferError("Kan het serverproces van de pipe niet openen")
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = w.DWORD(len(buf))
        if not k.QueryFullProcessImageNameW(proc, 0, buf, ctypes.byref(size)):
            raise SnifferError("Kan het programma achter de pipe niet bepalen")
        return Path(buf.value)
    finally:
        k.CloseHandle(proc)


class _ServiceStatusProcess(ctypes.Structure):
    _fields_ = [
        (n, ctypes.c_ulong)
        for n in (
            "type",
            "state",
            "controls",
            "exit_code",
            "service_exit_code",
            "checkpoint",
            "wait_hint",
            "process_id",
            "flags",
        )
    ]


class _QueryServiceConfig(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_ulong),
        ("start_type", ctypes.c_ulong),
        ("error_control", ctypes.c_ulong),
        ("binary_path", ctypes.c_wchar_p),
        ("load_order_group", ctypes.c_wchar_p),
        ("tag_id", ctypes.c_ulong),
        ("dependencies", ctypes.c_wchar_p),
        ("start_name", ctypes.c_wchar_p),
        ("display_name", ctypes.c_wchar_p),
    ]


def _service_info(name: str = SERVICE_NAME) -> tuple[int, str]:
    """(proces-ID, geregistreerd programma) van de service, volgens de Service Control
    Manager. Een gewone gebruiker mag dit opvragen, alleen een administrator wijzigen."""
    import ctypes.wintypes as w

    a = ctypes.WinDLL("advapi32", use_last_error=True)  # type: ignore[attr-defined]
    a.OpenSCManagerW.argtypes = [w.LPCWSTR, w.LPCWSTR, w.DWORD]
    a.OpenSCManagerW.restype = w.HANDLE
    a.OpenServiceW.argtypes = [w.HANDLE, w.LPCWSTR, w.DWORD]
    a.OpenServiceW.restype = w.HANDLE
    a.QueryServiceStatusEx.argtypes = [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD, w.LPDWORD]
    a.QueryServiceStatusEx.restype = w.BOOL
    a.QueryServiceConfigW.argtypes = [w.HANDLE, w.LPVOID, w.DWORD, w.LPDWORD]
    a.QueryServiceConfigW.restype = w.BOOL
    a.CloseServiceHandle.argtypes = [w.HANDLE]

    scm = a.OpenSCManagerW(None, None, _SC_MANAGER_CONNECT)
    if not scm:
        raise SnifferError("Kan de servicebeheerder niet openen")
    try:
        svc = a.OpenServiceW(scm, name, _SERVICE_QUERY_CONFIG | _SERVICE_QUERY_STATUS)
        if not svc:
            raise SnifferError(f"Service {name} niet gevonden")
        try:
            status = _ServiceStatusProcess()
            needed = w.DWORD()
            if not a.QueryServiceStatusEx(
                svc, 0, ctypes.byref(status), ctypes.sizeof(status), ctypes.byref(needed)
            ):
                raise SnifferError("Kan de status van de service niet opvragen")
            buf = ctypes.create_string_buffer(8192)
            if not a.QueryServiceConfigW(svc, buf, len(buf), ctypes.byref(needed)):
                raise SnifferError("Kan de configuratie van de service niet opvragen")
            config = ctypes.cast(buf, ctypes.POINTER(_QueryServiceConfig)).contents
            return status.process_id, config.binary_path or ""
        finally:
            a.CloseServiceHandle(svc)
    finally:
        a.CloseServiceHandle(scm)


def service_binary(command_line: str) -> str:
    """Programma uit een service-opdrachtregel: ``"C:\\pad\\x.exe" arg`` → ``C:\\pad\\x.exe``."""
    text = command_line.strip()
    if text.startswith('"'):
        end = text.find('"', 1)
        return text[1:end] if end > 0 else text[1:]
    return text


def read_pipe(name: str = PIPE_NAME, expected_exe: Path | None | bool = True) -> bytes | None:
    """Lees één momentopname. None = geen pipe (service niet geïnstalleerd of gestopt).

    ``expected_exe``: True = het moet de geïnstalleerde service zijn (proces-ID van de pipe
    = proces-ID van de service, en de service wijst naar ons exe in Program Files);
    een Path = dat programma (eigen processen, voor tests); False = niet controleren.
    """
    if sys.platform != "win32":
        return None
    import ctypes.wintypes as w

    k = _kernel32()
    handle = None
    for _ in range(2):
        handle = k.CreateFileW(name, _GENERIC_READ, 0, None, _OPEN_EXISTING, 0, None)
        if handle != _INVALID_HANDLE:
            break
        err = ctypes.get_last_error()
        if err == _ERROR_FILE_NOT_FOUND:
            return None
        if err == _ERROR_PIPE_BUSY:
            k.WaitNamedPipeW(name, 1000)
            continue
        raise SnifferError(f"Pipe openen mislukt (Windows-fout {err})")
    else:
        raise SnifferError("Pipe blijft bezet")
    try:
        if expected_exe is True:
            pid = _server_pid(k, handle)
            svc_pid, command = _service_info()
            if pid != svc_pid:
                raise SnifferError(
                    f"Pipe wordt aangeboden door een onbekend programma (proces {pid})"
                )
            want, got = expected_server_exe(), service_binary(command)
            if want is None or os.path.normcase(got) != os.path.normcase(want):
                raise SnifferError(f"Service start een onverwacht programma: {got}")
        elif isinstance(expected_exe, Path):
            got_path = _server_image(k, handle)
            if os.path.normcase(got_path) != os.path.normcase(expected_exe):
                raise SnifferError(f"Pipe wordt aangeboden door een onbekend programma: {got_path}")
        elif expected_exe is None:
            raise SnifferError("Geen verwacht programma bekend")
        chunks: list[bytes] = []
        total = 0
        buf = ctypes.create_string_buffer(65536)
        read = w.DWORD()
        while True:
            ok = k.ReadFile(handle, buf, len(buf), ctypes.byref(read), None)
            if read.value:
                chunks.append(buf.raw[: read.value])
                total += read.value
                if total > MAX_PAYLOAD:
                    raise SnifferError("Antwoord van de service is te groot")
            if not ok:
                err = ctypes.get_last_error()
                if err in (_ERROR_BROKEN_PIPE, _ERROR_PIPE_NOT_CONNECTED):
                    break
                if err == _ERROR_MORE_DATA:
                    continue
                raise SnifferError(f"Lezen van de pipe mislukt (Windows-fout {err})")
            if read.value == 0:
                break
        return b"".join(chunks)
    finally:
        k.CloseHandle(handle)


def parse_payload(raw: bytes) -> SnifferSnapshot:
    try:
        snap = SnifferSnapshot.model_validate_json(raw)
    except ValidationError as e:
        raise SnifferError("Onleesbaar antwoord van de service") from e
    if snap.version != PROTOCOL_VERSION:
        raise SnifferError(f"Andere versie van de service ({snap.version})")
    return snap


class IpSnifferClient:
    """Leest de service hoogstens om de ``CACHE_SECONDS``; nooit een exception naar buiten."""

    def __init__(self, reader: Callable[[], bytes | None] = read_pipe) -> None:
        self._reader = reader
        self._cache: tuple[float, SnifferReading] | None = None
        self._lock = asyncio.Lock()

    async def read(self) -> SnifferReading:
        async with self._lock:
            now = time.monotonic()
            if self._cache and now - self._cache[0] < CACHE_SECONDS:
                return self._cache[1]
            reading = await self._read()
            self._cache = (time.monotonic(), reading)
            return reading

    async def _read(self) -> SnifferReading:
        try:
            raw = await asyncio.wait_for(asyncio.to_thread(self._reader), READ_TIMEOUT)
            if raw is None:
                return SnifferReading(state=SnifferState.NOT_INSTALLED)
            return SnifferReading(state=SnifferState.RUNNING, snapshot=parse_payload(raw))
        except TimeoutError:
            return SnifferReading(state=SnifferState.ERROR, detail="Service antwoordt niet")
        except SnifferError as e:
            log.warning("IP-sniffer: %s", e)
            return SnifferReading(state=SnifferState.ERROR, detail=str(e))
        except OSError as e:
            return SnifferReading(state=SnifferState.ERROR, detail=f"Pipe: {e}")
