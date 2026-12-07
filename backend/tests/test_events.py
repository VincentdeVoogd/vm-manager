"""Live status: StatusMonitor (poller) en de WebSocket /api/events/ws."""

from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.config import Settings
from app.hypervisor.base import HypervisorUnavailable
from app.hypervisor.fake_backend import FakeBackend
from app.main import create_app
from app.models import PowerAction, StatusEvent
from app.services.status import StatusMonitor
from tests.conftest import TOKEN

ORIGIN = {"origin": "http://localhost:5173"}

# ---------- StatusMonitor ----------


async def _next(queue: asyncio.Queue[StatusEvent], timeout: float = 1.0) -> StatusEvent:
    return await asyncio.wait_for(queue.get(), timeout)


def _state(event: StatusEvent, vm_id: str) -> str:
    return next(v.power_state for v in event.vms if v.id == vm_id)


async def test_monitor_pushes_only_changes() -> None:
    backend = FakeBackend()
    monitor = StatusMonitor(backend, interval=0.01)
    async with monitor.subscribe() as queue:
        first = await _next(queue)
        assert _state(first, "FAKEWIN110001") == "off"
        assert first.error is None

        # Niets veranderd: geen nieuw bericht, ook al poll't hij intussen vaak.
        with pytest.raises(TimeoutError):
            await _next(queue, timeout=0.1)

        await backend.power("FAKEWIN110001", PowerAction.START)
        assert _state(await _next(queue), "FAKEWIN110001") == "on"
    assert monitor.subscriber_count == 0


async def test_monitor_shares_one_poller_and_stops_without_subscribers() -> None:
    backend = FakeBackend()
    calls = 0
    original = backend.list_vms

    async def counting():
        nonlocal calls
        calls += 1
        return await original()

    backend.list_vms = counting  # type: ignore[method-assign]
    monitor = StatusMonitor(backend, interval=0.05)
    async with monitor.subscribe() as a, monitor.subscribe() as b:
        await _next(a)
        await _next(b)
        await asyncio.sleep(0.2)
    polls = calls
    assert 2 <= polls <= 8  # één poller voor beide, niet twee
    await asyncio.sleep(0.2)
    assert calls == polls  # gestopt zonder abonnees


async def test_monitor_keeps_last_list_on_error() -> None:
    backend = FakeBackend()
    monitor = StatusMonitor(backend, interval=0.01)
    async with monitor.subscribe() as queue:
        ok = await _next(queue)

        async def broken():
            raise HypervisorUnavailable("vmrest is niet bereikbaar")

        backend.list_vms = broken  # type: ignore[method-assign]
        failed = await _next(queue)
        assert failed.error == "vmrest is niet bereikbaar"
        assert failed.vms == ok.vms


async def test_slow_reader_gets_only_latest() -> None:
    backend = FakeBackend()
    monitor = StatusMonitor(backend, interval=0.01)
    async with monitor.subscribe() as queue:
        await asyncio.sleep(0.05)  # niet lezen
        await backend.power("FAKEWIN110001", PowerAction.START)
        await asyncio.sleep(0.05)
        await backend.power("FAKEWIN110001", PowerAction.POWER_OFF)
        await backend.power("FAKEWIN110001", PowerAction.START)
        await asyncio.sleep(0.05)
        assert queue.qsize() == 1
        assert _state(await _next(queue), "FAKEWIN110001") == "on"


# ---------- WebSocket ----------


@pytest.fixture
def live_client() -> TestClient:
    app = create_app(Settings(hypervisor="fake", api_token=TOKEN, status_interval=0.5))
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as c:
        yield c


def _session(client: TestClient) -> str:
    r = client.post("/api/events/session")
    assert r.status_code == 200
    return r.json()["ws_path"]


def _close_and_wait(ws) -> None:
    ws.send({"type": "websocket.disconnect", "code": 1000})
    assert ws.receive()["type"] == "websocket.close"


def test_ws_sends_status_and_changes(live_client: TestClient) -> None:
    with live_client.websocket_connect(_session(live_client), headers=ORIGIN) as ws:
        first = json.loads(ws.receive_text())
        names = [v["name"] for v in first["vms"]]
        assert "Windows 11 x64" in names and first["error"] is None

        r = live_client.post("/api/vms/FAKEWIN110001/power", json={"action": "start"})
        assert r.status_code == 200
        changed = json.loads(ws.receive_text())
        win = next(v for v in changed["vms"] if v["id"] == "FAKEWIN110001")
        assert win["power_state"] == "on"
        _close_and_wait(ws)


def test_ws_session_needs_token(live_client: TestClient) -> None:
    r = live_client.post("/api/events/session", headers={"Authorization": "Bearer fout"})
    assert r.status_code == 401


@pytest.mark.parametrize("headers", [{}, {"origin": "https://evil.example"}])
def test_ws_rejects_bad_origin(live_client: TestClient, headers: dict[str, str]) -> None:
    path = _session(live_client)
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        live_client.websocket_connect(path, headers=headers),
    ):
        pass
    assert exc.value.code == 1008


def test_ws_ticket_single_use_and_scoped(live_client: TestClient) -> None:
    path = _session(live_client)
    with live_client.websocket_connect(path, headers=ORIGIN) as ws:
        ws.receive_text()
        _close_and_wait(ws)
    with pytest.raises(WebSocketDisconnect), live_client.websocket_connect(path, headers=ORIGIN):
        pass
    with (
        pytest.raises(WebSocketDisconnect),
        live_client.websocket_connect("/api/events/ws?ticket=verzonnen", headers=ORIGIN),
    ):
        pass
