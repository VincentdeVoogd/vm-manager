from __future__ import annotations

import asyncio
import json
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
from app.hypervisor.vmware.keymap import KeymapError
from app.hypervisor.vmware.netconfig import VMwareNetConfig
from app.hypervisor.vmware.vmrest import VmrestClient
from app.models import IpSource, NetworkType, PowerAction, PowerState
from tests.vmware_fixtures import BASE, ENC, KALI, ROUTER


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
        VmrestClient(BASE, ("u", "p")),
        VMwareNetConfig(fixtures, fixtures),
        vmnet_cache_seconds=0,
        vmnet_max_stale_seconds=0,
    )
    try:
        await b.get_vm(ROUTER)
        await b.get_vm(ROUTER)
        assert _vmnet_calls(mock_vmrest) == 2
    finally:
        await b.close()


async def test_stale_vmnets_are_refreshed_in_background(fixtures, mock_vmrest) -> None:
    # Na de cachetijd: meteen de vorige lijst, en één nieuwe ophaling op de achtergrond.
    b = VMwareBackend(VmrestClient(BASE, ("u", "p")), VMwareNetConfig(fixtures, fixtures))
    try:
        await b.warmup()
        assert _vmnet_calls(mock_vmrest) == 1
        stamp, vmnets = b._vmnet_cache
        b._vmnet_cache = (stamp - 60, vmnets)  # 60 s oud: verouderd, maar bruikbaar

        nets = await b.list_networks()
        await b.list_networks()  # zelfde achtergrondtaak, geen tweede ophaling
        assert b._vmnet_refresh is not None
        await b._vmnet_refresh
        assert _vmnet_calls(mock_vmrest) == 2
        assert b._vmnet_cache[0] >= stamp  # vernieuwd (niet meer 60 s oud)
        assert {n.id for n in nets} == {n.id for n in await b.list_networks()}
        assert _vmnet_calls(mock_vmrest) == 2  # nu weer vers
    finally:
        await b.close()


async def test_warmup_ignores_unreachable_vmrest(fixtures) -> None:
    b = VMwareBackend(
        VmrestClient("http://127.0.0.1:1/api", ("u", "p"), timeout=0.5),
        VMwareNetConfig(fixtures, fixtures),
    )
    try:
        await b.warmup()  # geen fout: de app start ook zonder vmrest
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


async def test_registry_subnet_and_seen_ip(fixtures, mock_vmrest) -> None:
    import ipaddress
    from datetime import UTC, datetime

    from app.hypervisor.vmware.registry import RegistryVmnet
    from app.models import IpSnifferState
    from app.services.ip_sniffer import IpSnifferClient

    seen_at = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
    payload = {
        "version": 1,
        "generated": seen_at.isoformat(),
        "networks": {"vmnet2": {"subnet": "10.9.9.0/24", "running": True}},
        "sightings": [
            # Router, adapter 1 (vmnet2, geen DHCP, geen Tools)
            {
                "network": "vmnet2",
                "mac": "00:0c:29:aa:00:02",
                "ip": "10.9.9.1",
                "via": "arp",
                "first_seen": seen_at.isoformat(),
                "last_seen": seen_at.isoformat(),
            },
            # Zelfde MAC op een ander netwerk: niet gebruiken
            {
                "network": "vmnet3",
                "mac": "00:0c:29:aa:00:02",
                "ip": "192.168.92.9",
                "via": "ip",
                "first_seen": seen_at.isoformat(),
                "last_seen": seen_at.isoformat(),
            },
        ],
    }
    reg = {"vmnet2": RegistryVmnet("vmnet2", "lab", ipaddress.IPv4Network("10.9.9.0/24"))}
    b = VMwareBackend(
        VmrestClient(BASE, ("u", "p")),
        VMwareNetConfig(fixtures, fixtures, lambda: reg),
        sniffer=IpSnifferClient(lambda: json.dumps(payload).encode()),
    )
    try:
        vm = await b.get_vm(ROUTER)
        custom = vm.adapters[1]
        assert (custom.ip.address, custom.ip.source, custom.ip.seen_at) == (
            "10.9.9.1",
            IpSource.SEEN,
            seen_at,
        )
        nets = {n.id: n for n in await b.list_networks()}
        assert (nets["vmnet2"].subnet, nets["vmnet2"].netmask) == ("10.9.9.0", "255.255.255.0")
        host = await b.get_host_info()
        assert host.ip_sniffer is not None
        assert host.ip_sniffer.state == IpSnifferState.RUNNING
        assert (host.ip_sniffer.networks, host.ip_sniffer.sightings) == (["vmnet2"], 2)
        assert host.ip_sniffer.active  # oude payload zonder "active": telt als actief
    finally:
        await b.close()


async def test_without_sniffer_service(fixtures, mock_vmrest) -> None:
    from app.models import IpSnifferState
    from app.services.ip_sniffer import IpSnifferClient

    b = VMwareBackend(
        VmrestClient(BASE, ("u", "p")),
        VMwareNetConfig(fixtures, fixtures),
        sniffer=IpSnifferClient(lambda: None),
    )
    try:
        assert (await b.get_vm(ROUTER)).adapters[1].ip.source == IpSource.UNKNOWN
        host = await b.get_host_info()
        assert host.ip_sniffer is not None
        assert host.ip_sniffer.state == IpSnifferState.NOT_INSTALLED
    finally:
        await b.close()


# ---------- toetsentabel vlak voor het starten ----------


@pytest.fixture
async def backend_keymap(fixtures: Path, tmp_path: Path):
    keymap = tmp_path / "vnckeymap" / "vmm-physical"
    keymap.parent.mkdir()
    keymap.write_text("0x0061 = 0x01e\n", encoding="utf-8")
    calls: list[int] = []

    def make() -> Path:
        calls.append(1)
        if getattr(make, "fail", False):
            raise KeymapError("us-tabel ontbreekt")
        return keymap

    b = VMwareBackend(
        VmrestClient(BASE, ("u", "p")), VMwareNetConfig(fixtures, fixtures), keymap=make
    )
    yield b, keymap, make
    await b.close()


def _enable_vnc(vmx: Path, extra: str = "") -> None:
    with vmx.open("a", encoding="utf-8") as f:
        f.write('RemoteDisplay.vnc.enabled = "TRUE"\nRemoteDisplay.vnc.port = "5950"\n' + extra)


async def test_start_sets_keymap_when_missing(backend_keymap, mock_vmrest, vm_dir) -> None:
    backend, keymap, _ = backend_keymap
    vmx = vm_dir / "kali.vmx"
    _enable_vnc(vmx)
    _set_power(mock_vmrest, KALI, "poweredOff")
    put = mock_vmrest.put(f"/vms/{KALI}/power").respond(json={"power_state": "poweredOn"})

    await backend.power(KALI, PowerAction.START)

    assert put.called
    assert f'RemoteDisplay.vnc.keyMapFile = "{keymap}"' in vmx.read_text(encoding="utf-8")
    assert len(list(vm_dir.glob("kali.vmx.vmm-backup-*"))) == 1


async def test_start_leaves_vmx_alone_when_not_needed(backend_keymap, mock_vmrest, vm_dir) -> None:
    backend, keymap, _ = backend_keymap
    # Router: console uit. Kali: tabel staat er al.
    _enable_vnc(vm_dir / "kali.vmx", f'RemoteDisplay.vnc.keyMapFile = "{keymap}"\n')
    for vm_id in (ROUTER, KALI):
        _set_power(mock_vmrest, vm_id, "poweredOff")
        mock_vmrest.put(f"/vms/{vm_id}/power").respond(json={"power_state": "poweredOn"})
    before = {p.name: p.read_bytes() for p in vm_dir.glob("*.vmx")}

    await backend.power(ROUTER, PowerAction.START)
    await backend.power(KALI, PowerAction.START)

    assert {p.name: p.read_bytes() for p in vm_dir.glob("*.vmx")} == before
    assert not list(vm_dir.glob("*.vmm-backup-*"))


async def test_resume_from_suspend_does_not_touch_vmx(backend_keymap, mock_vmrest, vm_dir) -> None:
    # Bij hervatten schrijft VMware de .vmx zelf opnieuw weg: dan niets wijzigen.
    backend, _, _ = backend_keymap
    vmx = vm_dir / "kali.vmx"
    _enable_vnc(vmx)
    before = vmx.read_bytes()
    _set_power(mock_vmrest, KALI, "suspended")
    mock_vmrest.put(f"/vms/{KALI}/power").respond(json={"power_state": "poweredOn"})

    await backend.power(KALI, PowerAction.START)

    assert vmx.read_bytes() == before


async def test_start_continues_when_keymap_unavailable(backend_keymap, mock_vmrest, vm_dir) -> None:
    backend, _, make = backend_keymap
    make.fail = True
    vmx = vm_dir / "kali.vmx"
    _enable_vnc(vmx)
    before = vmx.read_bytes()
    _set_power(mock_vmrest, KALI, "poweredOff")
    put = mock_vmrest.put(f"/vms/{KALI}/power").respond(json={"power_state": "poweredOn"})

    await backend.power(KALI, PowerAction.START)

    assert put.called
    assert vmx.read_bytes() == before


# ---------- VMware Tools-cd ----------


async def test_mount_tools_uses_vmrun_on_running_vm(backend_vmrun, mock_vmrest, vm_dir) -> None:
    backend, vmrun = backend_vmrun
    vmrun.running.append(vm_dir / "kali.vmx")
    _set_power(mock_vmrest, KALI, "poweredOn")
    await backend.mount_tools(KALI)
    assert ("installTools", str(vm_dir / "kali.vmx")) in vmrun.calls


async def test_mount_tools_refuses_vm_that_is_off(backend_vmrun, mock_vmrest) -> None:
    backend, vmrun = backend_vmrun
    _set_power(mock_vmrest, KALI, "poweredOff")
    with pytest.raises(ActionNotAllowed, match="Start de VM"):
        await backend.mount_tools(KALI)
    assert not any(c[0] == "installTools" for c in vmrun.calls)
