"""Console: VNC aan/uit, sessie-ticket, en de WebSocket → VNC (TCP)-proxy voor noVNC.

De proxy doet hetzelfde als websockify, maar in de backend zelf: geen extra proces en
dezelfde beveiliging (ticket + Origin) als de rest van de API.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Annotated

from fastapi import APIRouter, Body, HTTPException, Request, WebSocket, status
from starlette.websockets import WebSocketDisconnect

from app.hypervisor.base import HypervisorError, is_valid_vm_id
from app.models import ConsoleEnableRequest, ConsoleInfo, ConsoleSession
from app.routers.deps import Backend
from app.routers.vms import VmId
from app.services.console import TicketStore

log = logging.getLogger(__name__)

# Met token (hangt onder de /api-router met require_token).
router = APIRouter(prefix="/vms/{vm_id}/console", tags=["console"])
# Zonder token: de WebSocket controleert zelf ticket en Origin.
ws_router = APIRouter(prefix="/api/vms/{vm_id}/console", tags=["console"])

_CHUNK = 64 * 1024
_CONNECT_TIMEOUT = 5.0


def _tickets(request: Request | WebSocket) -> TicketStore:
    return request.app.state.console_tickets


@router.post(
    "/enable",
    responses={409: {"description": "VM staat niet uit, is versleuteld, of niet bevestigd"}},
)
async def enable_console(
    vm_id: VmId, body: Annotated[ConsoleEnableRequest, Body()], backend: Backend
) -> ConsoleInfo:
    """Zet VNC aan in de .vmx (alleen op 127.0.0.1). Maakt eerst een backup."""
    if not body.confirm:
        raise HTTPException(status.HTTP_409_CONFLICT, "Bevestiging (confirm: true) vereist")
    return await backend.enable_console(vm_id)


@router.post("/disable")
async def disable_console(
    vm_id: VmId, body: Annotated[ConsoleEnableRequest, Body()], backend: Backend
) -> ConsoleInfo:
    if not body.confirm:
        raise HTTPException(status.HTTP_409_CONFLICT, "Bevestiging (confirm: true) vereist")
    return await backend.disable_console(vm_id)


@router.post("/session")
async def console_session(vm_id: VmId, request: Request, backend: Backend) -> ConsoleSession:
    """Eenmalig ticket (30 s) voor de WebSocket, plus het VNC-wachtwoord als we het kennen."""
    target = await backend.console_target(vm_id)  # 409 als VNC uit staat of de VM niet draait
    ticket = _tickets(request).issue(vm_id)
    return ConsoleSession(
        ws_path=f"/api/vms/{vm_id}/console/ws?ticket={ticket}", password=target.password
    )


@ws_router.websocket("/ws")
async def console_ws(websocket: WebSocket, vm_id: str, ticket: str = "") -> None:
    allowed_origins: list[str] = websocket.app.state.ws_allowed_origins
    origin = websocket.headers.get("origin")
    # Origin-check: anders kan elke website in je browser een WebSocket naar localhost openen.
    if origin not in allowed_origins:
        log.warning("Console-WebSocket geweigerd: Origin %r niet toegestaan", origin)
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return
    if not is_valid_vm_id(vm_id) or not _tickets(websocket).redeem(ticket, vm_id):
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return

    backend = websocket.app.state.backend
    # noVNC vraagt het subprotocol "binary"; we antwoorden het alleen als het gevraagd is.
    subprotocol = "binary" if "binary" in websocket.scope.get("subprotocols", []) else None
    await websocket.accept(subprotocol=subprotocol)

    try:
        target = await backend.console_target(vm_id)
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(target.host, target.port), _CONNECT_TIMEOUT
        )
    except (HypervisorError, OSError, TimeoutError) as exc:
        log.warning("Console %s: geen verbinding met VNC: %s", vm_id, exc)
        await websocket.close(code=status.WS_1011_INTERNAL_ERROR, reason="VNC niet bereikbaar")
        return

    log.info("Console %s geopend (poort %s)", vm_id, target.port)
    tasks = [
        asyncio.create_task(_ws_to_tcp(websocket, writer)),
        asyncio.create_task(_tcp_to_ws(reader, websocket)),
    ]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        writer.close()
        with contextlib.suppress(OSError):
            await writer.wait_closed()
        with contextlib.suppress(RuntimeError):
            await websocket.close()
        log.info("Console %s gesloten", vm_id)


async def _ws_to_tcp(websocket: WebSocket, writer: asyncio.StreamWriter) -> None:
    with contextlib.suppress(WebSocketDisconnect):
        while True:
            message = await websocket.receive()
            if message["type"] == "websocket.disconnect":
                return
            data = message.get("bytes")
            if data is None:  # tekstframes horen niet bij RFB; negeren
                continue
            writer.write(data)
            await writer.drain()


async def _tcp_to_ws(reader: asyncio.StreamReader, websocket: WebSocket) -> None:
    while data := await reader.read(_CHUNK):
        await websocket.send_bytes(data)
