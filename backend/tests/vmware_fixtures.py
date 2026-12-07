"""Gedeelde fixtures voor tests tegen de VMware-backend (nep-vmrest en nep-vmrun).

Geregistreerd als pytest-plugin in conftest.py, zodat elke testmodule ze kan gebruiken.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
import respx

from app.hypervisor.vmware.backend import VMwareBackend
from app.hypervisor.vmware.netconfig import VMwareNetConfig
from app.hypervisor.vmware.vmrest import VmrestClient
from app.hypervisor.vmware.vmrun import Vmrun, VmrunError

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


class FakeVmrun(Vmrun):
    """Neemt vmrun-commando's op i.p.v. ze uit te voeren."""

    def __init__(self, running: list[Path] | None = None, fail: str | None = None) -> None:
        super().__init__(Path("vmrun.exe"))
        self.calls: list[tuple[str, ...]] = []
        self.timeouts: list[float | None] = []
        self.running = running or []
        self.fail = fail
        # Optioneel: wordt (in de vmrun-thread) aangeroepen met de argumenten, bv. om de
        # .vmsd te schrijven en dan te "hangen" zoals vmrun bij een lazy snapshot.
        self.on_call: Callable[[tuple[str, ...]], None] | None = None

    def _run_sync(self, *args: str, timeout: float | None = None) -> str:
        self.calls.append(args)
        self.timeouts.append(timeout)
        if self.on_call is not None:
            self.on_call(args)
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
