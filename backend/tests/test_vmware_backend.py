from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

import httpx
import pytest
import respx

from app.hypervisor.base import (
    ActionFailed,
    ActionNotAllowed,
    HypervisorError,
    HypervisorUnavailable,
    VMNotFound,
)
from app.hypervisor.vmware.backend import VMwareBackend
from app.hypervisor.vmware.netconfig import VMwareNetConfig
from app.hypervisor.vmware.vmrest import VmrestClient
from app.hypervisor.vmware.vmrun import Vmrun, VmrunError
from app.models import IpSource, NetworkType, PowerAction, PowerState

BASE = "http://127.0.0.1:8697/api"
ROUTER, KALI, ENC = "ROUTERID0001", "KALIID000001", "ENCRYPTED001"


@pytest.fixture
def vm_dir(tmp_path: Path, fixtures: Path) -> Path:
    for name in ("router.vmx", "kali.vmx", "encrypted.vmx"):
        shutil.copy(fixtures / name, tmp_path / name)
    return tmp_path


@pytest.fixture
def mock_vmrest(vm_dir: Path):
    with respx.mock(base_url=BASE, assert_all_called=False) as m:
        m.get("/vms").respond(
            json=[
                {"id": ROUTER, "path": str(vm_dir / "router.vmx")},
                {"id": KALI, "path": str(vm_dir / "kali.vmx")},
                {"id": ENC, "path": str(vm_dir / "encrypted.vmx")},
            ]
        )
        # Echt antwoord van vmrest 1.3.1 voor een versleutelde VM
        m.get(f"/vms/{ENC}/power").respond(
            500, json={"Code": 110, "Message": "The virtual machine is encrypted"}
        )
        m.get(f"/vms/{ROUTER}/power").respond(json={"power_state": "poweredOn"})
        m.get(f"/vms/{KALI}/power").respond(json={"power_state": "poweredOn"})
        # Router heeft geen Tools → vmrest geeft een fout
        m.get(f"/vms/{ROUTER}/nicips").respond(500, json={"Code": 106, "Message": "no tools"})
        m.get(f"/vms/{KALI}/nicips").respond(
            json={
                "nics": [
                    {"mac": "00:0c:29:cc:00:01", "ip": ["fe80::1/64", "10.2.0.10/24"]},
                    # Echt formaat van vmrest 1.3.1: adapter met alleen IPv6 link-local
                    {"mac": "00:0c:29:cc:00:02", "ip": ["fe80::2/64"]},
                ]
            }
        )
        m.get("/vmnet").respond(
            json={
                "num": 2,
                "vmnets": [
                    {
                        "name": "vmnet1",
                        "type": "hostOnly",
                        "dhcp": "true",
                        "subnet": "192.168.56.0",
                        "mask": "255.255.255.0",
                    },
                    {
                        "name": "vmnet3",
                        "type": "hostOnly",
                        "dhcp": "true",
                        "subnet": "192.168.92.0",
                        "mask": "255.255.255.0",
                    },
                ],
            }
        )
        m.get("/vmnet/vmnet1/mactoip").respond(json={"num": 0, "mactoips": []})
        m.get("/vmnet/vmnet3/mactoip").respond(json={"num": 0, "mactoips": []})
        yield m


@pytest.fixture
async def backend(fixtures: Path):
    b = VMwareBackend(VmrestClient(BASE, ("u", "p")), VMwareNetConfig(fixtures, fixtures))
    yield b
    await b.close()


async def test_list_vms(backend, mock_vmrest) -> None:
    vms = await backend.list_vms()
    assert [(v.name, v.cpus, v.power_state, v.encrypted) for v in vms] == [
        ("Kali", 4, PowerState.ON, False),
        ("Router", 1, PowerState.ON, False),
        ("Windows", 2, PowerState.UNKNOWN, True),
    ]
    # Basic auth wordt meegestuurd
    assert mock_vmrest.calls[0].request.headers["authorization"].startswith("Basic ")


async def test_get_vm_adapters_and_ip_sources(backend, mock_vmrest) -> None:
    vm = await backend.get_vm(ROUTER)
    assert vm.tools_running is False
    nat, custom, lan = vm.adapters
    # NAT-adapter → vmnet3 (uit vmnetnat.conf), IP uit DHCP-lease
    assert (nat.network_id, nat.network_type) == ("vmnet3", NetworkType.NAT)
    assert nat.ip.address == "192.168.92.137" and nat.ip.source == IpSource.DHCP_LEASE
    assert (custom.network_id, custom.network_type) == ("vmnet2", NetworkType.CUSTOM)
    assert custom.ip.source == IpSource.UNKNOWN
    assert (lan.network_name, lan.network_type) == ("DMZ", NetworkType.LAN_SEGMENT)
    assert lan.connected_at_power_on is False

    kali = await backend.get_vm(KALI)
    assert kali.tools_running is True
    assert kali.adapters[0].ip.address == "10.2.0.10"
    assert kali.adapters[0].ip.source == IpSource.TOOLS
    assert kali.adapters[1].network_type == NetworkType.BRIDGED
    assert kali.adapters[1].ip.address is None
    assert "geen IPv4" in (kali.adapters[1].ip.detail or "")


async def test_encrypted_vm_has_no_guessed_adapters(backend, mock_vmrest) -> None:
    vm = await backend.get_vm(ENC)
    # ethernet0.present staat in klare tekst, maar connectionType zit in encryption.data:
    # niet terugvallen op "bridged".
    assert vm.encrypted and vm.adapters == []


async def test_vmnet_only_in_dhcp_conf_is_hidden_when_unused(backend, mock_vmrest) -> None:
    # vmrest kent vmnet1 niet (geen host-adapter), vmnetdhcp.conf nog wel: overblijfsel.
    mock_vmrest.get("/vmnet").respond(
        json={
            "vmnets": [
                {
                    "name": "vmnet3",
                    "type": "nat",
                    "dhcp": "true",
                    "subnet": "192.168.92.0",
                    "mask": "255.255.255.0",
                }
            ]
        }
    )
    nets = {n.id: n for n in await backend.list_networks()}
    assert "vmnet1" not in nets
    assert nets["vmnet3"].type == NetworkType.NAT


async def test_networks(backend, mock_vmrest) -> None:
    nets = {n.id: n for n in await backend.list_networks()}
    assert nets["vmnet3"].type == NetworkType.NAT
    assert nets["vmnet3"].gateway == "192.168.92.2" and nets["vmnet3"].internet
    assert nets["vmnet1"].type == NetworkType.HOST_ONLY and nets["vmnet1"].vms == []
    assert {m.vm_name for m in nets["vmnet2"].vms} == {"Router", "Kali"}
    assert nets["vmnet0"].warning  # Kali hangt bridged
    assert [n.type for n in nets.values()][0] == NetworkType.BRIDGED


async def test_powered_off_vm_skips_tools(backend, mock_vmrest) -> None:
    mock_vmrest.get(f"/vms/{KALI}/power").respond(json={"power_state": "poweredOff"})
    vm = await backend.get_vm(KALI)
    assert vm.power_state == PowerState.OFF and vm.tools_running is None
    assert not any(c.request.url.path.endswith(f"{KALI}/nicips") for c in mock_vmrest.calls)


async def test_unknown_vm(backend, mock_vmrest) -> None:
    with pytest.raises(VMNotFound):
        await backend.get_vm("ONBEKEND")


async def test_vmrest_down(backend) -> None:
    with respx.mock(base_url=BASE) as m:
        m.get("/vms").mock(side_effect=httpx.ConnectError("refused"))
        with pytest.raises(HypervisorUnavailable):
            await backend.list_vms()
        assert await backend.vmrest.ping() is False


async def test_vmrest_bad_credentials(backend) -> None:
    with respx.mock(base_url=BASE) as m:
        m.get("/vms").respond(401)
        with pytest.raises(HypervisorUnavailable, match="credentials"):
            await backend.list_vms()


async def test_rejects_non_vmx_path(backend, tmp_path) -> None:
    with respx.mock(base_url=BASE, assert_all_called=False) as m:
        m.get("/vms").respond(json=[{"id": "EVIL", "path": str(tmp_path / "secrets.txt")}])
        m.get("/vms/EVIL/power").respond(json={"power_state": "poweredOff"})
        with pytest.raises(HypervisorError, match="Onverwacht VM-pad"):
            await backend.list_vms()


# ---------- Mijlpaal 2: power-acties ----------


class FakeVmrun(Vmrun):
    """Neemt vmrun-commando's op i.p.v. ze uit te voeren."""

    def __init__(self, running: list[Path] | None = None, fail: str | None = None) -> None:
        super().__init__(Path("vmrun.exe"))
        self.calls: list[tuple[str, ...]] = []
        self.running = running or []
        self.fail = fail

    def _run_sync(self, *args: str) -> str:
        self.calls.append(args)
        if self.fail and args[0] != "list":
            raise VmrunError(self.fail)
        if args[0] == "list":
            lines = [f"Total running VMs: {len(self.running)}", *map(str, self.running)]
            return "\n".join(lines)
        return ""


@pytest.fixture
async def backend_vmrun(fixtures: Path, vm_dir: Path):
    vmrun = FakeVmrun(running=[vm_dir / "encrypted.vmx"])
    b = VMwareBackend(VmrestClient(BASE, ("u", "p")), VMwareNetConfig(fixtures, fixtures), vmrun)
    yield b, vmrun
    await b.close()


async def test_power_via_vmrest_sends_plain_body(backend, mock_vmrest) -> None:
    mock_vmrest.get(f"/vms/{KALI}/power").respond(json={"power_state": "poweredOff"})
    put = mock_vmrest.put(f"/vms/{KALI}/power").respond(json={"power_state": "poweredOn"})
    await backend.power(KALI, PowerAction.START)
    request = put.calls.last.request
    assert request.content == b"on"
    assert request.headers["content-type"] == "application/vnd.vmware.vmw.rest-v1+json"


async def test_power_returns_new_state(backend, mock_vmrest) -> None:
    put = mock_vmrest.put(f"/vms/{KALI}/power").respond(json={"power_state": "paused"})
    # Na de PUT vraagt de backend de status opnieuw op.
    mock_vmrest.get(f"/vms/{KALI}/power").side_effect = [
        httpx.Response(200, json={"power_state": "poweredOn"}),
        httpx.Response(200, json={"power_state": "paused"}),
    ]
    result = await backend.power(KALI, PowerAction.PAUSE)
    assert put.calls.last.request.content == b"pause"
    assert result.power_state == PowerState.PAUSED


async def test_invalid_transition_does_not_call_vmware(backend, mock_vmrest) -> None:
    put = mock_vmrest.put(f"/vms/{KALI}/power")
    with pytest.raises(ActionNotAllowed):
        await backend.power(KALI, PowerAction.START)  # staat al aan
    assert not put.called


async def test_shutdown_without_tools_gives_hint(backend, mock_vmrest) -> None:
    mock_vmrest.put(f"/vms/{ROUTER}/power").respond(
        500, json={"Code": 125, "Message": "VMware Tools are not running"}
    )
    with pytest.raises(ActionFailed, match="VMware Tools") as info:
        await backend.power(ROUTER, PowerAction.SHUTDOWN)
    assert "Forceer uit" in str(info.value)


async def test_encrypted_vm_status_via_vmrun(backend_vmrun, mock_vmrest) -> None:
    b, vmrun = backend_vmrun
    vms = {v.id: v for v in await b.list_vms()}
    assert vms[ENC].power_state == PowerState.ON  # vmrest weigerde, vmrun list zegt 'aan'
    assert sum(1 for c in vmrun.calls if c[0] == "list") == 1  # één keer per request


async def test_encrypted_vm_suspended_via_vmss(backend_vmrun, mock_vmrest, vm_dir) -> None:
    b, vmrun = backend_vmrun
    vmrun.running = []
    (vm_dir / "encrypted-abc123.vmss").write_bytes(b"")
    assert (await b.get_vm(ENC)).power_state == PowerState.SUSPENDED


async def test_encrypted_vm_actions_use_vmrun(backend_vmrun, mock_vmrest, vm_dir) -> None:
    b, vmrun = backend_vmrun
    put = mock_vmrest.put(f"/vms/{ENC}/power")
    await b.power(ENC, PowerAction.POWER_OFF)
    assert ("stop", str(vm_dir / "encrypted.vmx"), "hard") in vmrun.calls
    assert not put.called


async def test_encrypted_vm_failure_explains(backend_vmrun, mock_vmrest) -> None:
    b, vmrun = backend_vmrun
    vmrun.fail = "The virtual machine is encrypted"
    with pytest.raises(ActionFailed, match="versleutelde VM"):
        await b.power(ENC, PowerAction.SUSPEND)
    # Nooit een wachtwoord (-vp) meegeven
    assert all("-vp" not in c for c in vmrun.calls)


async def test_start_with_gui_uses_vmrun(backend_vmrun, mock_vmrest, vm_dir) -> None:
    b, vmrun = backend_vmrun
    mock_vmrest.get(f"/vms/{KALI}/power").respond(json={"power_state": "poweredOff"})
    put = mock_vmrest.put(f"/vms/{KALI}/power")
    await b.power(KALI, PowerAction.START, gui=True)
    assert ("start", str(vm_dir / "kali.vmx"), "gui") in vmrun.calls
    assert not put.called


async def test_one_action_at_a_time(backend, mock_vmrest) -> None:
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_put(request):
        started.set()
        await release.wait()
        return httpx.Response(200, json={"power_state": "paused"})

    mock_vmrest.put(f"/vms/{KALI}/power").mock(side_effect=slow_put)
    first = asyncio.create_task(backend.power(KALI, PowerAction.PAUSE))
    await started.wait()
    with pytest.raises(ActionNotAllowed, match="al een actie"):
        await backend.power(KALI, PowerAction.PAUSE)
    release.set()
    await first


def _vmnet_calls(mock) -> int:
    return sum(1 for c in mock.calls if c.request.url.path.endswith("/api/vmnet"))


async def test_vmnet_list_is_cached(backend, mock_vmrest) -> None:
    await backend.get_vm(ROUTER)
    await backend.get_vm(KALI)
    await backend.list_networks()
    assert _vmnet_calls(mock_vmrest) == 1  # trage call (~2,3 s) maar één keer binnen de cachetijd


async def test_vmnet_cache_expires(fixtures, mock_vmrest) -> None:
    b = VMwareBackend(
        VmrestClient(BASE, ("u", "p")), VMwareNetConfig(fixtures, fixtures), vmnet_cache_seconds=0
    )
    try:
        await b.get_vm(ROUTER)
        await b.get_vm(ROUTER)
        assert _vmnet_calls(mock_vmrest) == 2
    finally:
        await b.close()


# ---------- console (VNC) ----------


def _set_power(mock, vm_id: str, state: str) -> None:
    mock.get(f"/vms/{vm_id}/power").respond(json={"power_state": state})


async def test_enable_console_writes_vmx_with_backup(backend, mock_vmrest, vm_dir) -> None:
    _set_power(mock_vmrest, KALI, "poweredOff")
    vmx = vm_dir / "kali.vmx"
    # Andere VM heeft al poort 5901
    with (vm_dir / "router.vmx").open("a", encoding="utf-8") as f:
        f.write('RemoteDisplay.vnc.enabled = "TRUE"\nRemoteDisplay.vnc.port = "5901"\n')
    with vmx.open("a", encoding="utf-8") as f:
        f.write('RemoteDisplay.vnc.key = "oud"\n')

    info = await backend.enable_console(KALI)

    assert info.enabled and info.local_only and info.password_known
    assert info.port is not None and info.port != 5901
    text = vmx.read_text(encoding="utf-8")
    assert 'RemoteDisplay.vnc.ip = "127.0.0.1"' in text
    assert "vnc.key" not in text  # oud versluierd wachtwoord weg
    assert len(list(vm_dir.glob("kali.vmx.vmm-backup-*"))) == 1

    detail = await backend.get_vm(KALI)
    assert detail.console == info


async def test_enable_console_keeps_existing_password(backend, mock_vmrest, vm_dir) -> None:
    _set_power(mock_vmrest, KALI, "poweredOff")
    with (vm_dir / "kali.vmx").open("a", encoding="utf-8") as f:
        f.write('RemoteDisplay.vnc.password = "bestaand"\nRemoteDisplay.vnc.port = "5950"\n')
    info = await backend.enable_console(KALI)
    text = (vm_dir / "kali.vmx").read_text(encoding="utf-8")
    assert 'RemoteDisplay.vnc.password = "bestaand"' in text
    assert info.port == 5950


async def test_enable_console_refuses_running_vm(backend, mock_vmrest, vm_dir) -> None:
    before = (vm_dir / "kali.vmx").read_bytes()
    with pytest.raises(ActionNotAllowed, match="uit staat"):
        await backend.enable_console(KALI)
    assert (vm_dir / "kali.vmx").read_bytes() == before
    assert not list(vm_dir.glob("*.vmm-backup-*"))


async def test_enable_console_refuses_suspended_vm(backend, mock_vmrest) -> None:
    _set_power(mock_vmrest, KALI, "suspended")
    with pytest.raises(ActionNotAllowed):
        await backend.enable_console(KALI)


async def test_enable_console_refuses_encrypted_vm(backend_vmrun, mock_vmrest, vm_dir) -> None:
    with pytest.raises(ActionNotAllowed, match="Versleutelde"):
        await backend_vmrun[0].enable_console(ENC)
    assert not list(vm_dir.glob("*.vmm-backup-*"))


async def test_disable_console(backend, mock_vmrest, vm_dir) -> None:
    _set_power(mock_vmrest, KALI, "poweredOff")
    await backend.enable_console(KALI)
    info = await backend.disable_console(KALI)
    assert info.enabled is False


async def test_console_target(backend, mock_vmrest, vm_dir) -> None:
    with (vm_dir / "kali.vmx").open("a", encoding="utf-8") as f:
        f.write(
            'RemoteDisplay.vnc.enabled = "TRUE"\nRemoteDisplay.vnc.port = "5907"\n'
            'RemoteDisplay.vnc.password = "pw123456"\n'
        )
    target = await backend.console_target(KALI)
    assert (target.host, target.port, target.password) == ("127.0.0.1", 5907, "pw123456")
    _set_power(mock_vmrest, KALI, "poweredOff")
    with pytest.raises(ActionNotAllowed, match="Start de VM"):
        await backend.console_target(KALI)


async def test_console_target_requires_vnc(backend, mock_vmrest) -> None:
    with pytest.raises(ActionNotAllowed, match="VNC staat niet aan"):
        await backend.console_target(KALI)
