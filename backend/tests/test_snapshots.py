from __future__ import annotations

import asyncio
import shutil
import threading
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app.hypervisor.base import ActionFailed, ActionNotAllowed, SnapshotNotFound
from app.hypervisor.vmware.snapshots import VmsdInfo, VmsdSnapshot, parse_vmsd, read_vmsd
from app.hypervisor.vmware.vmrun import Vmrun, VmrunError
from app.models import PowerAction
from tests.vmware_fixtures import ENC, KALI

# ---------- .vmsd lezen ----------


def test_parse_vmsd(fixtures: Path) -> None:
    info = parse_vmsd((fixtures / "kali.vmsd").read_text(encoding="utf-8"))
    assert [(s.uid, s.name, s.parent_uid) for s in info.snapshots] == [
        ("1", "basis", None),
        ("2", "na update", "1"),
        ("3", "proef a/b", "1"),
    ]
    assert info.current_uid == "2"
    assert info.snapshots[0].created == datetime(2026, 12, 7, 15, 37, 24, 88000, tzinfo=UTC)
    # createTimeLow negatief: als unsigned 32-bit lezen
    assert info.snapshots[1].created == datetime(2026, 12, 7, 16, 48, 39, 75960, tzinfo=UTC)
    assert info.snapshots[0].description is None
    assert info.snapshots[1].description == "Tools en updates"


def test_vmrun_paths(fixtures: Path) -> None:
    info = parse_vmsd((fixtures / "kali.vmsd").read_text(encoding="utf-8"))
    assert info.vmrun_path("1") == "basis"
    assert info.vmrun_path("2") == "basis/na update"
    assert info.vmrun_path("3") is None  # "/" in de naam
    assert info.vmrun_path("99") is None


def test_vmrun_path_broken_or_cyclic_chain() -> None:
    def snap(uid: str, parent: str | None) -> VmsdSnapshot:
        return VmsdSnapshot(uid, f"s{uid}", None, None, parent)

    assert VmsdInfo([snap("1", "9")], None).vmrun_path("1") is None
    assert VmsdInfo([snap("1", "2"), snap("2", "1")], None).vmrun_path("1") is None


def test_parse_vmsd_empty_and_bad_current() -> None:
    assert parse_vmsd("").snapshots == []
    info = parse_vmsd('snapshot.current = "7"\nsnapshot0.uid = "1"\n')
    assert info.current_uid is None  # verwijst naar niets
    assert info.snapshots[0].name == "Snapshot 1"
    assert info.snapshots[0].created is None


def test_read_vmsd_missing_file(tmp_path: Path) -> None:
    assert read_vmsd(tmp_path / "vm.vmx").snapshots == []


# ---------- vmrun ----------


def _args(run) -> list[str]:
    return run.call_args.args[0][3:]  # zonder exe, -T, ws


async def test_vmrun_snapshot_commands() -> None:
    vmrun = Vmrun(Path("vmrun.exe"))
    vmx = Path(r"C:\VMs\a b\a b.vmx")
    done = type("P", (), {"returncode": 0, "stdout": "", "stderr": ""})()
    with patch("subprocess.run", return_value=done) as run:
        await vmrun.snapshot(vmx, "na update")
        assert _args(run) == ["snapshot", str(vmx), "na update"]
        assert run.call_args.kwargs["timeout"] == Vmrun.SNAPSHOT_TIMEOUT
        assert "shell" not in run.call_args.kwargs
        await vmrun.revert_to_snapshot(vmx, "basis/na update")
        assert _args(run) == ["revertToSnapshot", str(vmx), "basis/na update"]
        await vmrun.delete_snapshot(vmx, "basis", with_children=True)
        assert _args(run) == ["deleteSnapshot", str(vmx), "basis", "andDeleteChildren"]
        await vmrun.delete_snapshot(vmx, "basis", with_children=False)
        assert _args(run) == ["deleteSnapshot", str(vmx), "basis"]
        await vmrun.pause(vmx)
        assert run.call_args.kwargs["timeout"] == vmrun.timeout  # standaard blijft


# ---------- VMwareBackend ----------


@pytest.fixture
def kali_vmsd(vm_dir: Path, fixtures: Path) -> Path:
    return Path(shutil.copy(fixtures / "kali.vmsd", vm_dir / "kali.vmsd"))


async def test_backend_lists_snapshots(backend_vmrun, mock_vmrest, kali_vmsd) -> None:
    backend, _ = backend_vmrun
    result = await backend.list_snapshots(KALI)
    assert result.supported and result.current_id == "2"
    assert [(s.id, s.is_current, s.actionable) for s in result.snapshots] == [
        ("1", False, True),
        ("2", True, True),
        ("3", False, False),
    ]


async def test_backend_no_vmsd_means_no_snapshots(backend_vmrun, mock_vmrest) -> None:
    backend, _ = backend_vmrun
    assert (await backend.list_snapshots(KALI)).snapshots == []


async def test_backend_create_snapshot(backend_vmrun, mock_vmrest, kali_vmsd, vm_dir) -> None:
    backend, vmrun = backend_vmrun
    await backend.create_snapshot(KALI, "voor aanval")
    assert vmrun.calls[-1] == ("snapshot", str(vm_dir / "kali.vmx"), "voor aanval")


def _lazy_vmrun(vmrun, vmsd: Path, release: threading.Event, fail: str | None = None) -> None:
    """Gedraag je als vmrun bij een draaiende VM: de snapshot staat meteen in de .vmsd,
    maar vmrun keert pas terug als het geheugen weggeschreven is (``release``)."""

    def on_call(args: tuple[str, ...]) -> None:
        if args[0] != "snapshot":
            return
        with vmsd.open("a", encoding="utf-8") as f:
            f.write(
                f'snapshot3.uid = "4"\nsnapshot3.parent = "2"\n'
                f'snapshot3.displayName = "{args[2]}"\nsnapshot.current = "4"\n'
            )
        assert release.wait(5), "test vergat release.set()"
        if fail:
            raise VmrunError(fail)

    vmrun.on_call = on_call


async def _finish_background(backend) -> None:
    for _, task in list(backend._pending_snapshots.values()):
        await asyncio.gather(task, return_exceptions=True)
    await asyncio.sleep(0)  # done-callback laten lopen


async def test_running_vm_snapshot_returns_before_memory_is_written(
    backend_vmrun, mock_vmrest, kali_vmsd
) -> None:
    backend, vmrun = backend_vmrun
    backend._snapshot_poll_seconds = 0.01
    release = threading.Event()
    _lazy_vmrun(vmrun, kali_vmsd, release)

    result = await backend.create_snapshot(KALI, "draaiend")

    assert result.pending is not None and result.pending.name == "draaiend"
    assert result.current_id == "4"
    assert [s.name for s in result.snapshots][-1] == "draaiend"
    # Zolang vmrun bezig is: andere acties op deze VM wachten, met duidelijke uitleg.
    with pytest.raises(ActionNotAllowed, match="geheugen"):
        await backend.power(KALI, PowerAction.PAUSE)
    with pytest.raises(ActionNotAllowed, match="geheugen"):
        await backend.revert_snapshot(KALI, "1")
    assert (await backend.list_snapshots(KALI)).pending is not None

    release.set()
    await _finish_background(backend)

    after = await backend.list_snapshots(KALI)
    assert after.pending is None and after.background_error is None
    await backend.revert_snapshot(KALI, "1")  # lock is weer vrij


async def test_running_vm_snapshot_background_failure_is_reported_once(
    backend_vmrun, mock_vmrest, kali_vmsd
) -> None:
    backend, vmrun = backend_vmrun
    backend._snapshot_poll_seconds = 0.01
    release = threading.Event()
    _lazy_vmrun(vmrun, kali_vmsd, release, fail="Insufficient disk space")

    assert (await backend.create_snapshot(KALI, "draaiend")).pending is not None
    release.set()
    await _finish_background(backend)

    first = await backend.list_snapshots(KALI)
    assert first.background_error is not None and "disk space" in first.background_error
    assert (await backend.list_snapshots(KALI)).background_error is None


async def test_snapshot_immediate_failure_releases_lock(
    backend_vmrun, mock_vmrest, kali_vmsd
) -> None:
    backend, vmrun = backend_vmrun
    vmrun.fail = "Insufficient disk space"
    with pytest.raises(ActionFailed, match="disk space"):
        await backend.create_snapshot(KALI, "nieuw")
    assert not backend._pending_snapshots
    vmrun.fail = None
    result = await backend.create_snapshot(KALI, "nieuw")  # lock niet blijven hangen
    assert result.pending is None


async def test_backend_create_duplicate_name(backend_vmrun, mock_vmrest, kali_vmsd) -> None:
    backend, vmrun = backend_vmrun
    with pytest.raises(ActionNotAllowed, match="bestaat al"):
        await backend.create_snapshot(KALI, "basis")
    assert not any(c[0] == "snapshot" for c in vmrun.calls)


async def test_backend_revert_uses_full_path(backend_vmrun, mock_vmrest, kali_vmsd, vm_dir) -> None:
    backend, vmrun = backend_vmrun
    await backend.revert_snapshot(KALI, "2")
    assert vmrun.calls[-1] == ("revertToSnapshot", str(vm_dir / "kali.vmx"), "basis/na update")


async def test_backend_delete(backend_vmrun, mock_vmrest, kali_vmsd, vm_dir) -> None:
    backend, vmrun = backend_vmrun
    await backend.delete_snapshot(KALI, "1", with_children=True)
    assert vmrun.calls[-1] == (
        "deleteSnapshot",
        str(vm_dir / "kali.vmx"),
        "basis",
        "andDeleteChildren",
    )


async def test_backend_unknown_or_unaddressable(backend_vmrun, mock_vmrest, kali_vmsd) -> None:
    backend, vmrun = backend_vmrun
    with pytest.raises(SnapshotNotFound):
        await backend.revert_snapshot(KALI, "42")
    with pytest.raises(ActionNotAllowed, match="/"):
        await backend.delete_snapshot(KALI, "3")
    assert not vmrun.calls


async def test_backend_encrypted_vm(backend_vmrun, mock_vmrest) -> None:
    backend, vmrun = backend_vmrun
    assert (await backend.list_snapshots(ENC)).supported is False
    with pytest.raises(ActionNotAllowed, match="Versleutelde"):
        await backend.create_snapshot(ENC, "x")
    assert not any(c[0] == "snapshot" for c in vmrun.calls)


async def test_backend_vmrun_error(backend_vmrun, mock_vmrest, kali_vmsd) -> None:
    backend, vmrun = backend_vmrun
    vmrun.fail = "The snapshot does not exist"
    with pytest.raises(ActionFailed, match="Terugzetten mislukt"):
        await backend.revert_snapshot(KALI, "1")


# ---------- API (FakeBackend) ----------

URL = "/api/vms/FAKEKALI00001/snapshots"


def test_api_list(client: TestClient) -> None:
    body = client.get(URL).json()
    assert body["supported"] is True
    assert [s["name"] for s in body["snapshots"]] == ["Schone installatie", "Tools + updates"]
    assert body["current_id"] == body["snapshots"][1]["id"]


def test_api_create(client: TestClient) -> None:
    r = client.post(URL, json={"name": "Voor de aanval"})
    assert r.status_code == 201
    body = r.json()
    new = body["snapshots"][-1]
    assert new["name"] == "Voor de aanval" and new["is_current"]
    assert new["parent_id"] == body["snapshots"][1]["id"]


@pytest.mark.parametrize(
    "name", ["", " spatie", "a/b", 'a"b', "-optie", "x" * 81, "regel\neinde", "back\\slash"]
)
def test_api_create_rejects_bad_names(client: TestClient, name: str) -> None:
    assert client.post(URL, json={"name": name}).status_code == 422


def test_api_create_duplicate(client: TestClient) -> None:
    r = client.post(URL, json={"name": "Schone installatie"})
    assert r.status_code == 409


def test_api_revert_needs_confirm(client: TestClient) -> None:
    first = client.get(URL).json()["snapshots"][0]["id"]
    assert client.post(f"{URL}/{first}/revert", json={"confirm": False}).status_code == 409
    r = client.post(f"{URL}/{first}/revert", json={"confirm": True})
    assert r.status_code == 200
    assert r.json()["current_id"] == first


def test_api_delete_reparents_children(client: TestClient) -> None:
    snaps = client.get(URL).json()["snapshots"]
    r = client.delete(f"{URL}/{snaps[0]['id']}")
    assert r.status_code == 200
    remaining = r.json()["snapshots"]
    assert [s["name"] for s in remaining] == ["Tools + updates"]
    assert remaining[0]["parent_id"] is None


def test_api_delete_with_children(client: TestClient) -> None:
    first = client.get(URL).json()["snapshots"][0]["id"]
    r = client.delete(f"{URL}/{first}", params={"with_children": "true"})
    body = r.json()
    assert (body["current_id"], body["snapshots"], body["pending"]) == (None, [], None)


def test_api_unknown_and_invalid_ids(client: TestClient) -> None:
    assert client.delete(f"{URL}/999").status_code == 404
    assert client.delete(f"{URL}/..%2Fx").status_code in (404, 422)
    assert client.delete(f"{URL}/abc").status_code == 422
    assert client.get("/api/vms/ONBEKEND/snapshots").status_code == 404


def test_api_needs_token(client: TestClient) -> None:
    r = client.get(URL, headers={"Authorization": "Bearer fout"})
    assert r.status_code == 401
