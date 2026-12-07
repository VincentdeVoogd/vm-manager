"""Live status: één poller in de backend die wijzigingen naar alle open vensters stuurt.

Waarom niet elke browser zelf laten pollen? Eén ronde (alle VM's) kost ~0,4 s bij 18 VM's
(vmrest + .vmx lezen). Met meerdere tabbladen zou dat vermenigvuldigen. Nu poll't de backend
alleen zolang er minstens één venster verbonden is, en stuurt hij alleen iets als er echt
iets veranderd is. Zo zie je ook wijzigingen die buiten de app gebeuren (bv. een VM die je
in Workstation start of afsluit).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator

from app.hypervisor.base import HypervisorBackend, HypervisorError
from app.models import StatusEvent

log = logging.getLogger(__name__)


class StatusMonitor:
    def __init__(self, backend: HypervisorBackend, interval: float = 3.0) -> None:
        self._backend = backend
        self._interval = interval
        self._subscribers: set[asyncio.Queue[StatusEvent]] = set()
        self._task: asyncio.Task[None] | None = None
        self._last: StatusEvent | None = None

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)

    @contextlib.asynccontextmanager
    async def subscribe(self) -> AsyncIterator[asyncio.Queue[StatusEvent]]:
        """Wachtrij met de laatste status. Wie traag leest, krijgt alleen de nieuwste
        (maxsize 1): oude toestanden zijn niet interessant."""
        queue: asyncio.Queue[StatusEvent] = asyncio.Queue(maxsize=1)
        if self._last is not None:
            queue.put_nowait(self._last)
        self._subscribers.add(queue)
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run())
        try:
            yield queue
        finally:
            self._subscribers.discard(queue)
            if not self._subscribers:
                await self.close()

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        self._last = None  # zonder poller wordt de laatste status vanzelf oud

    async def _run(self) -> None:
        while True:
            event = await self._poll()
            if event != self._last:
                self._last = event
                for queue in self._subscribers:
                    _put_latest(queue, event)
            await asyncio.sleep(self._interval)

    async def _poll(self) -> StatusEvent:
        try:
            return StatusEvent(vms=await self._backend.list_vms())
        except HypervisorError as exc:
            # Laatst bekende lijst houden: een korte hapering van vmrest mag de zijbalk
            # niet leegmaken.
            vms = self._last.vms if self._last else []
            return StatusEvent(vms=vms, error=str(exc))
        except Exception:  # noqa: BLE001 - de poller mag nooit stilvallen
            log.exception("Live status ophalen mislukte")
            vms = self._last.vms if self._last else []
            return StatusEvent(vms=vms, error="Interne fout bij het ophalen van de status")


def _put_latest(queue: asyncio.Queue[StatusEvent], event: StatusEvent) -> None:
    if queue.full():
        with contextlib.suppress(asyncio.QueueEmpty):
            queue.get_nowait()
    queue.put_nowait(event)
