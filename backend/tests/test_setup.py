"""Instelscherm: vmrest-gegevens testen, bewaren en vmrest zelf starten (mijlpaal 8)."""

from __future__ import annotations

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app.desktop import parse_args, setup_logging, watch_parent
from app.hypervisor.base import ActionFailed, HypervisorUnavailable
from app.hypervisor.vmware.backend import VMwareBackend
from app.hypervisor.vmware.netconfig import VMwareNetConfig
from app.hypervisor.vmware.vmrest import AuthCheck, VmrestClient
from app.main import create_app
from tests.conftest import TOKEN
from tests.vmware_fixtures import BASE


def _auth_header(user: str, pw: str) -> str:
    request = httpx.Request("GET", BASE)
    next(httpx.BasicAuth(user, pw).auth_flow(request))
    return request.headers["Authorization"]


@pytest.fixture
def vmrest_auth():
    """Nep-vmrest die alleen vince/goed aanvaardt."""
    good = _auth_header("vince", "goed")
    with respx.mock(base_url=BASE, assert_all_called=False) as m:
        m.get("/vms").mock(
            side_effect=lambda req: httpx.Response(
                200 if req.headers.get("Authorization") == good else 401, json=[]
            )
        )
        yield m


class FakeLauncher:
    def __init__(self, mock: respx.MockRouter | None = None) -> None:
        self.calls = 0
        self.mock = mock

    async def ensure(self) -> None:
        self.calls += 1

    def stop(self) -> None:
        pass


def _backend(fixtures, tmp_path, creds=None, **kw) -> VMwareBackend:
    return VMwareBackend(
        VmrestClient(BASE, creds),
        VMwareNetConfig(fixtures, fixtures),
        vmrest_cfg=tmp_path / "vmrest.cfg",
        **kw,
    )


async def test_check_auth(vmrest_auth) -> None:
    client = VmrestClient(BASE, None)
    assert await client.check_auth() == AuthCheck.UNAUTHORIZED
    assert await client.check_auth(("vince", "fout")) == AuthCheck.UNAUTHORIZED
    assert await client.check_auth(("vince", "goed")) == AuthCheck.OK
    await client.close()


async def test_check_auth_unreachable() -> None:
    with respx.mock(base_url=BASE) as m:
        m.get("/vms").mock(side_effect=httpx.ConnectError("weigert"))
        assert await VmrestClient(BASE, None).check_auth() == AuthCheck.UNREACHABLE


async def test_status_without_credentials(fixtures, tmp_path, vmrest_auth) -> None:
    (tmp_path / "vmrest.cfg").write_text("x")
    status = await _backend(fixtures, tmp_path).setup_status()
    assert not status.ready and status.vmrest_reachable and not status.authenticated
    assert status.vmrest_configured is True
    assert "wachtwoord" in (status.message or "")


async def test_configure_saves_only_good_credentials(fixtures, tmp_path, vmrest_auth) -> None:
    saved: list[tuple[str, str]] = []
    backend = _backend(fixtures, tmp_path, save_credentials=lambda u, p: saved.append((u, p)))

    with pytest.raises(ActionFailed):
        await backend.configure_vmrest("vince", "fout")
    assert saved == [] and backend.vmrest.user is None

    status = await backend.configure_vmrest("vince", "goed")
    assert status.ready and status.user == "vince"
    assert saved == [("vince", "goed")]
    # De gewone client gebruikt nu de nieuwe gegevens.
    assert await backend.vmrest.check_auth() == AuthCheck.OK


async def test_unreachable_starts_launcher_and_explains(fixtures, tmp_path) -> None:
    launcher = FakeLauncher()
    backend = _backend(fixtures, tmp_path, launcher=launcher)
    with respx.mock(base_url=BASE) as m:
        m.get("/vms").mock(side_effect=httpx.ConnectError("weigert"))
        status = await backend.setup_status()
        assert launcher.calls == 1
        assert not status.ready and not status.vmrest_reachable
        # Geen vmrest.cfg → nooit 'vmrest -C' gedaan: dat zeggen we erbij.
        assert status.vmrest_configured is False and "vmrest -C" in (status.message or "")
        with pytest.raises(HypervisorUnavailable):
            await backend.configure_vmrest("vince", "goed")


def test_api_setup(fixtures, tmp_path, vmrest_auth, settings) -> None:
    saved: list[tuple[str, str]] = []
    backend = _backend(fixtures, tmp_path, save_credentials=lambda u, p: saved.append((u, p)))
    app = create_app(settings, backend=backend)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as c:
        assert c.get("/api/setup").json()["ready"] is False

        r = c.put("/api/setup/vmrest", json={"user": "vince", "password": "fout"})
        assert r.status_code == 409
        assert "fout" not in r.text  # wachtwoord komt nooit terug

        r = c.put("/api/setup/vmrest", json={"user": "vince", "password": "goed"})
        assert r.status_code == 200 and r.json()["ready"] is True
        assert "goed" not in r.text
        assert saved == [("vince", "goed")]

        # Ongeldige invoer wordt geweigerd vóór vmrest iets ziet.
        for body in (
            {"user": "a b", "password": "x"},
            {"user": "a:b", "password": "x"},
            {"user": "vince", "password": ""},
        ):
            assert c.put("/api/setup/vmrest", json=body).status_code == 422


def test_api_setup_needs_token(settings) -> None:
    from app.hypervisor.fake_backend import FakeBackend

    with TestClient(create_app(settings, backend=FakeBackend())) as c:
        assert c.get("/api/setup").status_code == 401


def test_fake_backend_is_ready(client) -> None:
    assert client.get("/api/setup").json()["ready"] is True
    assert client.put("/api/setup/vmrest", json={"user": "a", "password": "b"}).status_code == 409


def test_desktop_args() -> None:
    assert parse_args(["--port", "51234", "--parent-pid", "12"]).port == 51234
    with pytest.raises(SystemExit):
        parse_args(["--port", "80"])


def test_watch_parent_exits_when_parent_gone() -> None:
    import subprocess
    import sys

    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    exited: list[int] = []
    try:
        thread = watch_parent(child.pid, interval=0.05, exit_fn=exited.append)
        assert exited == []
        child.kill()
        child.wait()
        thread.join(timeout=5)
        assert exited == [0]
    finally:
        child.kill()


def test_desktop_logging_to_file(tmp_path, monkeypatch) -> None:
    import logging
    import sys

    root = logging.getLogger()
    old_handlers, old_level = root.handlers[:], root.level
    monkeypatch.setattr(sys, "stdout", None)  # zoals PyInstaller --noconsole
    try:
        path = setup_logging(tmp_path / "logs")
        assert sys.stdout is not None
        logging.getLogger("vmm.test").info("hallo")
        logging.getLogger("uvicorn.error").info(
            '%s - "WebSocket %s" [accepted]', "127.0.0.1:5", "/api/events/ws?ticket=GEHEIM123&x=1"
        )
        root.handlers[0].flush()
        text = path.read_text(encoding="utf-8")
        assert "hallo" in text
        assert "GEHEIM123" not in text and "ticket=***&x=1" in text
    finally:
        for h in root.handlers:
            h.close()
        root.handlers[:], root.level = old_handlers, old_level
