from __future__ import annotations

from fastapi.testclient import TestClient

from app.hypervisor.base import HypervisorBackend, HypervisorUnavailable
from app.hypervisor.fake_backend import FakeBackend
from app.main import create_app


def test_health_without_token(client: TestClient) -> None:
    assert client.get("/health", headers={"Authorization": ""}).json() == {"status": "ok"}


def test_api_requires_token(client: TestClient) -> None:
    assert client.get("/api/vms", headers={"Authorization": ""}).status_code == 401
    assert client.get("/api/vms", headers={"Authorization": "Bearer fout"}).status_code == 401


def test_untrusted_host_rejected(client: TestClient) -> None:
    # DNS-rebinding: een vreemde Host-header wordt geweigerd.
    assert client.get("/api/vms", headers={"Host": "evil.example"}).status_code == 400


def test_cors_only_for_frontend(client: TestClient) -> None:
    ok = client.get("/health", headers={"Origin": "http://localhost:5173"})
    bad = client.get("/health", headers={"Origin": "https://evil.example"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert "access-control-allow-origin" not in bad.headers


def test_list_vms(client: TestClient) -> None:
    vms = client.get("/api/vms").json()
    names = [v["name"] for v in vms]
    assert names == ["Kali - Attacker", "pfSense", "WazuhUbuntu", "Windows 11 x64"]
    assert "adapters" not in vms[0]


def test_get_vm(client: TestClient) -> None:
    vm = client.get("/api/vms/FAKEPFSENSE01").json()
    assert vm["name"] == "pfSense"
    assert vm["adapters"][0]["ip"] == {
        "address": "192.168.92.137",
        "source": "dhcp_lease",
        "detail": None,
        "seen_at": None,
    }


def test_get_vm_not_found_and_invalid_id(client: TestClient) -> None:
    assert client.get("/api/vms/BESTAATNIET").status_code == 404
    assert client.get("/api/vms/..%5C..%5Cwindows").status_code in (404, 422)
    assert client.get("/api/vms/abc-def").status_code == 422


def test_networks(client: TestClient) -> None:
    nets = {n["id"]: n for n in client.get("/api/networks").json()}
    assert nets["vmnet0"]["warning"] and nets["vmnet0"]["vms"][0]["vm_name"] == "Windows 11 x64"
    assert nets["vmnet8"]["internet"] is True
    assert {m["vm_name"] for m in nets["vmnet2"]["vms"]} == {"pfSense", "Kali - Attacker"}
    assert nets["lan:52-fake"]["type"] == "lansegment"


def test_host(client: TestClient) -> None:
    host = client.get("/api/host").json()
    assert host["hypervisor"] == "fake" and host["hypervisor_reachable"] is True


class _DownBackend(FakeBackend):
    async def list_vms(self):  # type: ignore[override]
        raise HypervisorUnavailable("vmrest is niet bereikbaar")


def test_hypervisor_down_gives_502(settings) -> None:
    backend: HypervisorBackend = _DownBackend()
    with TestClient(create_app(settings, backend=backend)) as c:
        r = c.get("/api/vms", headers={"Authorization": "Bearer test-token-123"})
    assert r.status_code == 502
    assert r.json()["code"] == "hypervisor_unavailable"


def test_host_has_memory(client) -> None:
    memory = client.get("/api/host").json()["memory"]
    assert memory == {"total_mb": 32768, "available_mb": 20480}


def test_mount_tools(client: TestClient) -> None:
    assert client.post("/api/vms/FAKEPFSENSE01/tools/mount").status_code == 204
    off = client.post("/api/vms/FAKEWIN110001/tools/mount")
    assert off.status_code == 409
    assert (
        client.post("/api/vms/FAKEPFSENSE01/tools/mount", headers={"Authorization": ""}).status_code
        == 401
    )
