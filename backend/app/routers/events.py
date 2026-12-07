"""Live status via WebSocket: de backend stuurt de VM-lijst als er iets verandert."""

from __future__ import annotations

import asyncio
import contextlib
import logging

from fastapi import APIRouter, Request, WebSocket, status
from starlette.websockets import WebSocketDisconnect

from app.models import EventsSession
from app.security import ws_origin_allowed
from app.services.console import TicketStore
from app.services.status import StatusMonitor

log = logging.getLogger(__name__)

# Met token (hangt onder de /api-router met require_token).
router = APIRouter(prefix="/events", tags=["live status"])
# Zonder token: de WebSocket controleert zelf ticket en Origin (zoals de console).
ws_router = APIRouter(prefix="/api/events", tags=["live status"])

_SCOPE = "events"  # tickets voor deze WebSocket zijn niet bruikbaar voor een console


def _tickets(request: Request | WebSocket) -> TicketStore:
    return request.app.state.event_tickets


@router.post("/session")
async def events_session(request: Request) -> EventsSession:
    """Eenmalig ticket (30 s) voor de live-status-WebSocket."""
    ticket = _tickets(request).issue(_SCOPE)
    return EventsSession(ws_path=f"/api/events/ws?ticket={ticket}")


@ws_router.websocket("/ws")
async def events_ws(websocket: WebSocket, ticket: str = "") -> None:
    if not ws_origin_allowed(websocket) or not _tickets(websocket).redeem(ticket, _SCOPE):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    await websocket.accept()
    monitor: StatusMonitor = websocket.app.state.status_monitor

    async with monitor.subscribe() as queue:

        async def send() -> None:
            while True:
                event = await queue.get()
                await websocket.send_text(event.model_dump_json())

        sender = asyncio.create_task(send())
        try:
            # De client stuurt niets; receive() dient alleen om "verbinding weg" te merken.
            with contextlib.suppress(WebSocketDisconnect):
                while (await websocket.receive())["type"] != "websocket.disconnect":
                    pass
        finally:
            sender.cancel()
            with contextlib.suppress(asyncio.CancelledError, RuntimeError, WebSocketDisconnect):
                await sender
            with contextlib.suppress(RuntimeError):
                await websocket.close()
