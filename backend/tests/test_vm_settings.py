"""VM-instellingen: .vmx -> instellingen, gewenste instellingen -> .vmx-sleutels, en de API."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.hypervisor.base import ActionNotAllowed
from app.hypervisor.vmware.settings import (
    SettingsError,
    settings_from_vmx,
    settings_updates,
    vmrest_nic_target,
)
from app.hypervisor.vmware.vmx import parse_vmx, read_vmx, update_vmx_text
from app.models import AdapterSetting, VMSettings
from tests.vmware_fixtures import KALI

LAN = "lan:52 aa bb cc dd ee ff 00-11 22 33 44 55 66 77 88"
KNOWN = {"vmnet0", "vmnet1", "vmnet2", "vmnet3", "vmnet8", LAN}
CD = (
    'sata0:1.present = "TRUE"\n'
    'sata0:1.deviceType = "cdrom-image"\n'
    'sata0:1.fileName = "C:\\iso\\oud.iso"\n'
)


@pytest.fixture
def router(fixtures: Path) -> dict[str, str]:
    return read_vmx(fixtures / "router.vmx")


def _apply(vmx: dict[str, str], updates: dict[str, str | None]) -> dict[str, str]:
    """Wat er na het schrijven in de .vmx zou staan (zelfde code als het echte schrijven)."""
    text = "".join(f'{k} = "{v}"\n' for k, v in vmx.items())
    return parse_vmx(update_vmx_text(text, updates))


def _with(current: VMSettings, **changes: object) -> VMSettings:
    return current.model_copy(update=changes)


def test_reads_settings_from_vmx(router: dict[str, str]) -> None:
    s = settings_from_vmx(router, nat_device="vmnet3")
    assert (s.cpus, s.memory_mb, s.iso_path, s.cd_available) == (1, 4096, None, False)
    assert [(a.index, a.network_id, a.connected_at_power_on) for a in s.adapters] == [
        (0, "vmnet3", True),  # NAT-apparaat bij Vincent is vmnet3
        (1, "vmnet2", True),
        (2, LAN, False),  # ethernet3 heeft present = FALSE: telt niet mee
    ]


def test_no_changes_means_no_writes(router: dict[str, str]) -> None:
    current = settings_from_vmx(router, "vmnet3")
    assert settings_updates(router, current, known_networks=KNOWN, nat_device="vmnet3") == {}


def test_existing_socket_layout_is_left_alone(router: dict[str, str]) -> None:
    vmx = router | {"numvcpus": "4", "cpuid.corespersocket": "2"}
    current = settings_from_vmx(vmx, "vmnet3")
    adapters = [*current.adapters[:2]]  # alleen een adapter weg
    updates = settings_updates(
        vmx, _with(current, adapters=adapters), known_networks=KNOWN, nat_device="vmnet3"
    )
    assert "numvcpus" not in updates and "cpuid.coresPerSocket" not in updates


def test_cpu_and_memory(router: dict[str, str]) -> None:
    current = settings_from_vmx(router, "vmnet3")
    updates = settings_updates(
        router, _with(current, cpus=4, memory_mb=8192), known_networks=KNOWN, nat_device="vmnet3"
    )
    assert updates == {"numvcpus": "4", "cpuid.coresPerSocket": "4", "memsize": "8192"}


def test_move_adapter_to_other_networks(router: dict[str, str]) -> None:
    current = settings_from_vmx(router, "vmnet3")
    adapters = [
        AdapterSetting(index=0, network_id="vmnet0"),  # NAT -> bridged
        AdapterSetting(index=1, network_id=LAN),  # VMnet2 -> LAN segment
        AdapterSetting(index=2, network_id="vmnet8", connected_at_power_on=True),
    ]
    after = _apply(
        router,
        settings_updates(
            router, _with(current, adapters=adapters), known_networks=KNOWN, nat_device="vmnet3"
        ),
    )
    assert after["ethernet0.connectiontype"] == "bridged"
    assert after["ethernet1.connectiontype"] == "pvn"
    assert "ethernet1.vnet" not in after  # geen oude vnet meer
    assert after["ethernet1.pvnid"] == LAN.removeprefix("lan:")
    # vmnet8 is hier geen NAT (dat is vmnet3): dus custom + vnet.
    assert after["ethernet2.connectiontype"] == "custom"
    assert after["ethernet2.vnet"] == "VMnet8"
    assert "ethernet2.pvnid" not in after
    assert after["ethernet2.startconnected"] == "TRUE"
    # MAC blijft: de VM houdt zijn DHCP-reservaties.
    assert after["ethernet0.generatedaddress"] == "00:0C:29:AA:00:01"


def test_add_and_remove_adapters(router: dict[str, str]) -> None:
    current = settings_from_vmx(router, "vmnet3")
    adapters = [
        AdapterSetting(index=0, network_id="vmnet3"),
        AdapterSetting(network_id="vmnet1"),  # nieuw
    ]
    after = _apply(
        router,
        settings_updates(
            router, _with(current, adapters=adapters), known_networks=KNOWN, nat_device="vmnet3"
        ),
    )
    assert not any(k.startswith(("ethernet1.", "ethernet2.")) for k in after)
    # Nieuw nummer: 4, want 1-3 komen (nog of uitgeschakeld) voor in de .vmx.
    assert after["ethernet4.present"] == "TRUE"
    assert after["ethernet4.connectiontype"] == "hostonly"
    assert after["ethernet4.virtualdev"] == "e1000"  # zelfde soort kaart als de rest
    assert after["ethernet4.addresstype"] == "generated"
    assert "ethernet4.vnet" not in after


def test_rejects_unknown_network_and_missing_adapter(router: dict[str, str]) -> None:
    current = settings_from_vmx(router, "vmnet3")
    with pytest.raises(SettingsError, match="Onbekend netwerk"):
        settings_updates(
            router,
            _with(current, adapters=[AdapterSetting(network_id="vmnet19")]),
            known_networks=KNOWN,
        )
    with pytest.raises(SettingsError, match="bestaat niet"):
        settings_updates(
            router,
            _with(current, adapters=[AdapterSetting(index=7, network_id="vmnet2")]),
            known_networks=KNOWN,
        )


def test_iso_in_and_out() -> None:
    vmx = parse_vmx('numvcpus = "1"\nmemsize = "1024"\n' + CD)
    current = settings_from_vmx(vmx)
    assert current.cd_available and current.iso_path == "C:\\iso\\oud.iso"

    swap = settings_updates(vmx, _with(current, iso_path="D:\\nieuw.iso"), known_networks=KNOWN)
    assert swap == {
        "sata0:1.deviceType": "cdrom-image",
        "sata0:1.fileName": "D:\\nieuw.iso",
        "sata0:1.startConnected": "TRUE",
    }
    out = settings_updates(vmx, _with(current, iso_path=None), known_networks=KNOWN)
    assert out == {"sata0:1.startConnected": "FALSE"}


def test_iso_without_cd_drive(router: dict[str, str]) -> None:
    current = settings_from_vmx(router, "vmnet3")
    with pytest.raises(SettingsError, match="geen cd-station"):
        settings_updates(router, _with(current, iso_path="C:\\x.iso"), known_networks=KNOWN)


def test_model_validation() -> None:
    with pytest.raises(ValueError):
        VMSettings(cpus=0, memory_mb=1024, adapters=[])
    with pytest.raises(ValueError):
        VMSettings(cpus=1, memory_mb=1023, adapters=[])  # geen veelvoud van 4
    with pytest.raises(ValueError):
        AdapterSetting(network_id="../etc")
    with pytest.raises(ValueError, match="maar één keer"):
        VMSettings(
            cpus=1,
            memory_mb=1024,
            adapters=[AdapterSetting(index=0, network_id="vmnet1")] * 2,
        )


# ---------- met de echte VMware-backend (vmrest gemockt) ----------


def _set_power(mock, vm_id: str, state: str) -> None:
    mock.get(f"/vms/{vm_id}/power").respond(json={"power_state": state})


async def test_update_writes_vmx_with_backup(backend, mock_vmrest, vm_dir) -> None:
    _set_power(mock_vmrest, KALI, "poweredOff")
    current = await backend.get_settings(KALI)
    await backend.update_settings(KALI, _with(current, cpus=2, memory_mb=4096))
    text = (vm_dir / "kali.vmx").read_text(encoding="utf-8")
    assert 'numvcpus = "2"' in text and 'memsize = "4096"' in text
    assert len(list(vm_dir.glob("kali.vmx.vmm-backup-*"))) == 1


async def test_update_refuses_running_vm(backend, mock_vmrest, vm_dir) -> None:
    before = (vm_dir / "kali.vmx").read_bytes()
    current = await backend.get_settings(KALI)
    with pytest.raises(ActionNotAllowed, match="Terwijl de VM draait"):
        await backend.update_settings(KALI, _with(current, cpus=2))
    assert (vm_dir / "kali.vmx").read_bytes() == before


# ---------- netwerk wisselen terwijl de VM draait (via vmrest) ----------

KALI_NICS = {
    "num": 2,
    "nics": [
        # vmrest telt vanaf 1; koppelen gebeurt op MAC, niet op volgorde
        {"index": 2, "type": "bridged", "vmnet": "vmnet0", "macAddress": "00:0c:29:cc:00:02"},
        {"index": 1, "type": "custom", "vmnet": "vmnet2", "macAddress": "00:0c:29:cc:00:01"},
    ],
}


def test_vmrest_nic_target() -> None:
    assert vmrest_nic_target("vmnet0", "vmnet3") == ("bridged", "")
    assert vmrest_nic_target("vmnet3", "vmnet3") == ("nat", "")
    assert vmrest_nic_target("vmnet1", "vmnet3") == ("hostonly", "")
    assert vmrest_nic_target("vmnet5", "vmnet3") == ("custom", "vmnet5")


async def test_running_vm_lists_live_networks(backend, mock_vmrest) -> None:
    settings = await backend.get_settings(KALI)
    # bridged + wat vmrest kent (VMnets met host-adapter)
    assert settings.live_networks == ["vmnet0", "vmnet1", "vmnet3"]


async def test_switch_network_while_running(backend, mock_vmrest, vm_dir) -> None:
    mock_vmrest.get(f"/vms/{KALI}/nic").respond(json=KALI_NICS)
    put = mock_vmrest.put(f"/vms/{KALI}/nic/1").respond(json={})
    current = await backend.get_settings(KALI)
    adapters = [a.model_copy() for a in current.adapters]
    adapters[0].network_id = "vmnet1"  # eth0: VMnet2 -> host-only
    await backend.update_settings(KALI, _with(current, adapters=adapters))
    assert put.called
    assert json.loads(put.calls.last.request.content) == {"type": "hostonly", "vmnet": ""}
    # VMware past de .vmx zelf aan: wij schrijven niets (dus ook geen backup).
    assert not list(vm_dir.glob("kali.vmx.vmm-backup-*"))


async def test_switch_while_running_only_to_live_networks(backend, mock_vmrest) -> None:
    current = await backend.get_settings(KALI)
    adapters = [a.model_copy() for a in current.adapters]
    adapters[1].network_id = "vmnet2"  # intern VMnet zonder host-adapter: kent vmrest niet
    with pytest.raises(ActionNotAllowed, match="alleen als de VM uit staat"):
        await backend.update_settings(KALI, _with(current, adapters=adapters))
    with pytest.raises(ActionNotAllowed, match="Terwijl de VM draait"):
        await backend.update_settings(KALI, _with(current, adapters=current.adapters[:1]))


async def test_update_checks_iso_file(backend, mock_vmrest, vm_dir, tmp_path) -> None:
    _set_power(mock_vmrest, KALI, "poweredOff")
    current = await backend.get_settings(KALI)
    for bad in ("relatief.iso", str(tmp_path / "bestaat-niet.iso"), str(vm_dir / "kali.vmx")):
        with pytest.raises(ActionNotAllowed):
            await backend.update_settings(KALI, _with(current, iso_path=bad))
    assert not list(vm_dir.glob("*.vmm-backup-*"))


# ---------- API (nep-backend) ----------


def test_api_settings_roundtrip(client: TestClient) -> None:
    vm = "FAKEWIN110001"  # staat uit
    settings = client.get(f"/api/vms/{vm}/settings").json()
    assert settings["cpus"] == 2 and settings["adapters"][0]["network_id"] == "vmnet0"

    settings |= {"cpus": 4, "memory_mb": 4096}
    settings["adapters"] = [
        {"index": 0, "network_id": "vmnet8", "connected_at_power_on": True},
        {"network_id": "vmnet2", "connected_at_power_on": False},
    ]
    detail = client.put(f"/api/vms/{vm}/settings", json=settings)
    assert detail.status_code == 200
    body = detail.json()
    assert (body["cpus"], body["memory_mb"]) == (4, 4096)
    assert [(a["index"], a["network_id"]) for a in body["adapters"]] == [
        (0, "vmnet8"),
        (1, "vmnet2"),
    ]


def test_api_settings_refused_when_running_or_invalid(client: TestClient) -> None:
    running = client.get("/api/vms/FAKEPFSENSE01/settings").json()
    assert running["live_networks"]  # draait: alleen netwerk wisselen
    changed = running | {"cpus": running["cpus"] + 1}
    assert client.put("/api/vms/FAKEPFSENSE01/settings", json=changed).status_code == 409
    off = client.get("/api/vms/FAKEWIN110001/settings").json()
    bad = off | {"adapters": [{"network_id": "vmnet77"}]}
    assert client.put("/api/vms/FAKEWIN110001/settings", json=bad).status_code == 409
    assert client.put("/api/vms/FAKEWIN110001/settings", json=off | {"cpus": 0}).status_code == 422
