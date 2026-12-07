"""Hulpmiddelen voor de VNC-console: eenmalige tickets, poortkeuze en wachtwoorden."""

from __future__ import annotations

import secrets
import socket
import string
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass

VNC_PORT_RANGE = range(5901, 6000)
# VNC-authenticatie (DES) gebruikt maar de eerste 8 tekens van het wachtwoord.
VNC_PASSWORD_LENGTH = 8
_PASSWORD_ALPHABET = string.ascii_letters + string.digits


def generate_vnc_password() -> str:
    return "".join(secrets.choice(_PASSWORD_ALPHABET) for _ in range(VNC_PASSWORD_LENGTH))


def port_is_free(port: int, host: str = "127.0.0.1") -> bool:
    """Kan er nu iets op deze poort luisteren? (Ook VMware's 0.0.0.0 blokkeert dit.)"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind((host, port))
        except OSError:
            return False
    return True


def pick_vnc_port(
    taken: Iterable[int], is_free: Callable[[int], bool] = port_is_free
) -> int | None:
    """Eerste poort die geen andere VM in zijn .vmx heeft en die nu niet bezet is."""
    taken_set = set(taken)
    for port in VNC_PORT_RANGE:
        if port not in taken_set and is_free(port):
            return port
    return None


@dataclass(frozen=True)
class _Ticket:
    vm_id: str
    expires: float


class TicketStore:
    """Kortlevende, eenmalige tickets voor de console-WebSocket.

    Een browser kan bij een WebSocket geen Authorization-header meesturen. Daarom vraagt de
    frontend eerst (mét token) een ticket aan, en geeft dat mee in de WebSocket-URL. Het
    ticket werkt één keer, alleen voor die ene VM, en maar kort.
    """

    def __init__(self, ttl_seconds: float = 30.0, clock: Callable[[], float] = time.monotonic):
        self._ttl = ttl_seconds
        self._clock = clock
        self._tickets: dict[str, _Ticket] = {}
        self._lock = threading.Lock()

    def issue(self, vm_id: str) -> str:
        ticket = secrets.token_urlsafe(32)
        with self._lock:
            self._purge()
            self._tickets[ticket] = _Ticket(vm_id, self._clock() + self._ttl)
        return ticket

    def redeem(self, ticket: str, vm_id: str) -> bool:
        """True als het ticket geldig is voor deze VM. Altijd verbruikt, ook bij fout."""
        with self._lock:
            entry = self._tickets.pop(ticket, None)
        if entry is None or entry.expires < self._clock():
            return False
        return secrets.compare_digest(entry.vm_id, vm_id)

    def _purge(self) -> None:
        now = self._clock()
        for key in [k for k, t in self._tickets.items() if t.expires < now]:
            del self._tickets[key]
