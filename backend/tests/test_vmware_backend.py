from __future__ import annotations

import shutil
from pathlib import Path

import httpx
import pytest
import respx

from app.hypervisor.base import HypervisorError, HypervisorUnavailable, VMNotFound
from app.hypervisor.vmware.backend import VMwareBackend
from app.hypervisor.vmware.netconfig import VMwareNetConfig
from app.hypervisor.vmware.vmrest import VmrestClient
from app.models import IpSource, NetworkType, PowerState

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
