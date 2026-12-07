from __future__ import annotations

import socket
import socketserver
import threading
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.hypervisor.base import ConsoleTarget
from app.hypervisor.fake_backend import FakeBackend
from app.hypervisor.vmware.vmx import (
    VmxWriteError,
    parse_vmx,
    update_vmx_text,
    vnc_config,
    write_vmx_keys,
)
from app.main import create_app
from app.services.console import TicketStore, generate_vnc_password, pick_vnc_port
from tests.conftest import TOKEN

ORIGIN = {"origin": "http://localhost:5173"}

# ---------- .vmx schrijven ----------


def test_update_replaces_case_insensitive_and_keeps_crlf() -> None:
    text = 'displayName = "x"\r\nremotedisplay.vnc.enabled = "FALSE"\r\nmemsize = "2048"\r\n'
    out = update_vmx_text(text, {"RemoteDisplay.vnc.enabled": "TRUE"})
    assert out == 'displayName = "x"\r\nRemoteDisplay.vnc.enabled = "TRUE"\r\nmemsize = "2048"\r\n'


def test_update_appends_removes_and_dedupes() -> None:
    text = 'a = "1"\nRemoteDisplay.vnc.key = "xx"\nb = "2"\nb = "3"\n'
    out = update_vmx_text(text, {"RemoteDisplay.vnc.key": None, "b": "9", "new.key": "v"})
    assert out == 'a = "1"\nb = "9"\nnew.key = "v"\n'


def test_update_handles_mixed_line_endings() -> None:
    # Gemengd (meest LF), en geen regeleinde op het einde.
    text = 'a = "1"\nb = "2"\r\nx = "0"\nc = "3"'
    out = update_vmx_text(text, {"b": None, "c": "9", "d": "4"})
    assert out == 'a = "1"\nx = "0"\nc = "9"\nd = "4"\n'


def test_update_leaves_comments_alone() -> None:
    text = '# b = "commentaar"\nb = "1"\n'
    assert update_vmx_text(text, {"b": "2"}) == '# b = "commentaar"\nb = "2"\n'


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("a", 'x"\nevil = "1'),  # aanhalingsteken + regeleinde: injectie van extra sleutel
        ("a", "x\ry"),
        ("bad key", "v"),
        ("a=b", "v"),
        ("", "v"),
    ],
)
def test_update_rejects_injection(key: str, value: str) -> None:
    with pytest.raises(VmxWriteError):
        update_vmx_text('a = "1"\n', {key: value})


def test_write_makes_backup_first(tmp_path: Path) -> None:
    vmx = tmp_path / "vm.vmx"
    original = b'displayName = "Kali"\r\nmemsize = "2048"\r\n'
    vmx.write_bytes(original)
    backup = write_vmx_keys(vmx, {"memsize": "4096"}, now=datetime(2026, 12, 7, 10, 0, 0))
    assert backup.name == "vm.vmx.vmm-backup-20261207-100000"
    assert backup.read_bytes() == original
    assert vmx.read_bytes() == b'displayName = "Kali"\r\nmemsize = "4096"\r\n'
    # geen tijdelijke bestanden achtergelaten
    assert sorted(p.name for p in tmp_path.iterdir()) == ["vm.vmx", backup.name]


def test_backups_in_same_second_do_not_overwrite(tmp_path: Path) -> None:
    vmx = tmp_path / "vm.vmx"
    vmx.write_bytes(b'a = "origineel"\n')
    now = datetime(2026, 12, 7, 10, 0, 0)
    first = write_vmx_keys(vmx, {"a": "tussen"}, now=now)
    second = write_vmx_keys(vmx, {"a": "eind"}, now=now)
    assert first != second
    assert first.read_bytes() == b'a = "origineel"\n'
    assert second.read_bytes() == b'a = "tussen"\n'
    assert second.name.endswith("-1")


def test_write_only_vmx(tmp_path: Path) -> None:
    other = tmp_path / "vm.vmdk"
    other.write_text('a = "1"\n')
    with pytest.raises(VmxWriteError):
        write_vmx_keys(other, {"a": "2"})


def test_write_refuses_non_utf8(tmp_path: Path) -> None:
    vmx = tmp_path / "vm.vmx"
    vmx.write_bytes(b'displayName = "\xff\xfe"\n')
    with pytest.raises(VmxWriteError):
        write_vmx_keys(vmx, {"a": "2"})
    assert vmx.read_bytes() == b'displayName = "\xff\xfe"\n'
    assert len(list(tmp_path.iterdir())) == 1  # ook geen backup


def test_vnc_config_local_only() -> None:
    base = 'RemoteDisplay.vnc.enabled = "TRUE"\nRemoteDisplay.vnc.port = "5901"\n'
    exposed = vnc_config(parse_vmx(base))
    assert exposed.enabled and exposed.port == 5901 and not exposed.local_only
    local = vnc_config(parse_vmx(base + 'RemoteDisplay.vnc.ip = "127.0.0.1"\n'))
    assert local.local_only
    assert not vnc_config(parse_vmx(base + 'RemoteDisplay.vnc.ip = "0.0.0.0"\n')).local_only
    assert not vnc_config(parse_vmx(base + 'RemoteDisplay.vnc.ip = "rommel"\n')).local_only


# ---------- tickets, poorten, wachtwoorden ----------


def test_ticket_single_use_and_bound_to_vm() -> None:
    store = TicketStore()
    t = store.issue("VM1")
    assert not store.redeem(t, "VM2")  # verkeerde VM verbruikt het ticket ook
    assert not store.redeem(t, "VM1")
    t2 = store.issue("VM1")
    assert store.redeem(t2, "VM1")
    assert not store.redeem(t2, "VM1")
    assert not store.redeem("verzonnen", "VM1")


def test_ticket_expires() -> None:
    now = [100.0]
    store = TicketStore(ttl_seconds=30, clock=lambda: now[0])
    t = store.issue("VM1")
    now[0] += 31
    assert not store.redeem(t, "VM1")


def test_pick_vnc_port_skips_taken_and_busy() -> None:
    assert pick_vnc_port({5901, 5902}, is_free=lambda p: p != 5903) == 5904
    assert pick_vnc_port(range(5901, 6000), is_free=lambda p: True) is None


def test_vnc_password() -> None:
    pw = generate_vnc_password()
    assert len(pw) == 8 and pw.isalnum()
    assert generate_vnc_password() != pw


# ---------- API ----------


def test_detail_has_console(client: TestClient) -> None:
    console = client.get("/api/vms/FAKEKALI00001").json()["console"]
    assert console == {
        "enabled": True,
        "port": 5901,
        "local_only": True,
        "password_known": True,
        "physical_keymap": False,
    }


def test_enable_requires_confirm(client: TestClient) -> None:
    r = client.post("/api/vms/FAKEWIN110001/console/enable", json={"confirm": False})
    assert r.status_code == 409


def test_enable_requires_vm_off(client: TestClient) -> None:
    r = client.post("/api/vms/FAKEKALI00001/console/enable", json={"confirm": True})
    assert r.status_code == 409
    assert "uit staat" in r.json()["detail"]


def test_enable_and_disable(client: TestClient) -> None:
    r = client.post("/api/vms/FAKEWIN110001/console/enable", json={"confirm": True})
    assert r.status_code == 200
    info = r.json()
    assert info["enabled"] and info["local_only"]
    assert info["port"] not in (5901, 5902)  # bezet door andere nep-VM's
    r = client.post("/api/vms/FAKEWIN110001/console/disable", json={"confirm": True})
    assert r.json()["enabled"] is False


def test_console_needs_token(client: TestClient) -> None:
    r = client.post(
        "/api/vms/FAKEWIN110001/console/enable",
        json={"confirm": True},
        headers={"Authorization": "Bearer fout"},
    )
    assert r.status_code == 401


def test_session_needs_running_vm(client: TestClient) -> None:
    client.post("/api/vms/FAKEWIN110001/console/enable", json={"confirm": True})
    r = client.post("/api/vms/FAKEWIN110001/console/session")
    assert r.status_code == 409


# ---------- WebSocket-proxy ----------


class _FakeVnc(socketserver.BaseRequestHandler):
    """Stuurt een RFB-banner en echoot daarna alles terug."""

    def handle(self) -> None:
        self.request.sendall(b"RFB 003.008\n")
        while data := self.request.recv(4096):
            self.request.sendall(data)


@pytest.fixture
def vnc_server() -> Iterator[int]:
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _FakeVnc)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1]
    server.shutdown()
    server.server_close()


@pytest.fixture
def console_client(settings, vnc_server: int) -> Iterator[TestClient]:
    target = ConsoleTarget(host="127.0.0.1", port=vnc_server, password="geheim12")
    app = create_app(settings, backend=FakeBackend(console_targets={"FAKEKALI00001": target}))
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as c:
        yield c


def _session(c: TestClient) -> dict:
    r = c.post("/api/vms/FAKEKALI00001/console/session")
    assert r.status_code == 200
    return r.json()


def _close_and_wait(ws) -> None:
    """Netjes sluiten en wachten tot de proxy klaar is. Anders annuleert de testclient de
    app-taak terwijl die nog opruimt (race in de testclient, niet in de proxy)."""
    ws.send({"type": "websocket.disconnect", "code": 1000})
    assert ws.receive()["type"] == "websocket.close"


def test_ws_proxies_both_ways(console_client: TestClient) -> None:
    session = _session(console_client)
    assert session["password"] == "geheim12"
    with console_client.websocket_connect(
        session["ws_path"], headers=ORIGIN, subprotocols=["binary"]
    ) as ws:
        assert ws.accepted_subprotocol == "binary"
        assert ws.receive_bytes() == b"RFB 003.008\n"
        ws.send_bytes(b"\x01\x02hallo")
        assert ws.receive_bytes() == b"\x01\x02hallo"
        _close_and_wait(ws)


def test_ws_rejects_foreign_origin(console_client: TestClient) -> None:
    session = _session(console_client)
    with (
        pytest.raises(WebSocketDisconnect) as exc,
        console_client.websocket_connect(
            session["ws_path"], headers={"origin": "https://evil.example"}
        ),
    ):
        pass
    assert exc.value.code == 1008


def test_ws_rejects_missing_origin(console_client: TestClient) -> None:
    session = _session(console_client)
    with pytest.raises(WebSocketDisconnect), console_client.websocket_connect(session["ws_path"]):
        pass


def test_ws_ticket_is_single_use(console_client: TestClient) -> None:
    session = _session(console_client)
    with console_client.websocket_connect(session["ws_path"], headers=ORIGIN) as ws:
        ws.receive_bytes()
        _close_and_wait(ws)
    with (
        pytest.raises(WebSocketDisconnect),
        console_client.websocket_connect(session["ws_path"], headers=ORIGIN),
    ):
        pass


def test_ws_ticket_bound_to_vm(console_client: TestClient) -> None:
    ticket = _session(console_client)["ws_path"].split("ticket=")[1]
    with (
        pytest.raises(WebSocketDisconnect),
        console_client.websocket_connect(
            f"/api/vms/FAKEPFSENSE01/console/ws?ticket={ticket}", headers=ORIGIN
        ),
    ):
        pass


def test_ws_vnc_down_closes(settings) -> None:
    # Poort waar niets luistert
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        free_port = s.getsockname()[1]
    target = ConsoleTarget(host="127.0.0.1", port=free_port, password=None)
    app = create_app(settings, backend=FakeBackend(console_targets={"FAKEKALI00001": target}))
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as c:
        session = _session(c)
        with c.websocket_connect(session["ws_path"], headers=ORIGIN) as ws:
            with pytest.raises(WebSocketDisconnect) as exc:
                ws.receive_bytes()
            assert exc.value.code == 1011
