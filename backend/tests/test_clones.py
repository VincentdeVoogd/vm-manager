"""Klonen (gekoppeld/volledig) en template-modus: VMware-backend en API (nep-backend)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.hypervisor.base import ActionFailed, ActionNotAllowed, SnapshotNotFound
from app.hypervisor.vmware.snapshots import parse_vmsd
from app.hypervisor.vmware.vmrun import Vmrun
from app.hypervisor.vmware.vmx import read_vmx
from app.models import CloneType
from tests.vmware_fixtures import ENC, KALI, ROUTER

CLONE = "CLONEID00001"


@pytest.fixture
def vm_dir(tmp_path: Path, fixtures: Path) -> Path:
    """Zoals op schijf: elke VM in een eigen map onder één VM-map. De kloon komt dan
    naast het origineel terecht (``<tmp>/vms/<naam>``), niet buiten de testmap."""
    folder = tmp_path / "vms" / "kali"
    folder.mkdir(parents=True)
    for name in ("router.vmx", "kali.vmx", "encrypted.vmx"):
        shutil.copy(fixtures / name, folder / name)
    shutil.copy(fixtures / "kali.vmsd", folder / "kali.vmsd")
    # Origineel met VNC aan: de kloon mag die poort en dat wachtwoord niet overnemen.
    with (folder / "kali.vmx").open("a", encoding="utf-8") as f:
        f.write(
            'RemoteDisplay.vnc.enabled = "TRUE"\nRemoteDisplay.vnc.port = "5901"\n'
            'RemoteDisplay.vnc.password = "geheim12"\nRemoteDisplay.vnc.key = "oud"\n'
            'templateVM = "TRUE"\n'
        )
    return folder


def _clone_target(vm_dir: Path, name: str = "Kloon") -> Path:
    return vm_dir.parent / name / f"{name}.vmx"


@pytest.fixture
def cloning(backend_vmrun, mock_vmrest, vm_dir: Path):
    """vmrun clone nabootsen (bestanden + kloonlinks in de .vmsd's) en vmrest laten weten
    dat de kloon na registratie bestaat."""
    backend, vmrun = backend_vmrun
    vms = [
        {"id": ROUTER, "path": str(vm_dir / "router.vmx")},
        {"id": KALI, "path": str(vm_dir / "kali.vmx")},
        {"id": ENC, "path": str(vm_dir / "encrypted.vmx")},
    ]
    mock_vmrest.get("/vms").mock(side_effect=lambda _: httpx.Response(200, json=vms))

    def on_call(args: tuple[str, ...]) -> None:
        if args[0] != "clone":
            return
        src, target = Path(args[1]), Path(args[2])
        target.parent.mkdir()
        shutil.copy(src, target)
        if args[3] == "linked":
            (target.with_suffix(".vmsd")).write_text(f'cloneOf0 = "{src}"\nnumCloneOf = "1"\n')
            with src.with_suffix(".vmsd").open("a", encoding="utf-8") as f:
                f.write(f'snapshot0.numClones = "1"\nsnapshot0.clone0 = "{target}"\n')

    def register(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        vms.append({"id": CLONE, "path": body["path"]})
        return httpx.Response(201, json={"id": CLONE, "path": body["path"]})

    vmrun.on_call = on_call
    mock_vmrest.post("/vms/registration").mock(side_effect=register)
    mock_vmrest.get(f"/vms/{CLONE}/power").respond(json={"power_state": "poweredOff"})
    return backend, vmrun, mock_vmrest


# ---------- vmrun en .vmsd ----------


async def test_vmrun_clone_command() -> None:
    vmrun = Vmrun(Path("vmrun.exe"))
    done = type("P", (), {"returncode": 0, "stdout": "", "stderr": ""})()
    src, dst = Path(r"C:\VMs\a\a.vmx"), Path(r"C:\VMs\b c\b c.vmx")
    with patch("subprocess.run", return_value=done) as run:
        await vmrun.clone(src, dst, linked=True, snapshot="basis/na update", name="b c")
        assert run.call_args.args[0][3:] == [
            "clone",
            str(src),
            str(dst),
            "linked",
            "-snapshot=basis/na update",
            "-cloneName=b c",
        ]
        assert run.call_args.kwargs["timeout"] == Vmrun.CLONE_TIMEOUT
        await vmrun.clone(src, dst, linked=False, snapshot=None, name="x")
        assert run.call_args.args[0][3:] == ["clone", str(src), str(dst), "full", "-cloneName=x"]


def test_parse_vmsd_clone_links() -> None:
    info = parse_vmsd(
        'snapshot0.uid = "1"\nsnapshot0.numClones = "2"\n'
        'snapshot0.clone0 = "C:/a/a.vmx"\nsnapshot0.clone1 = "C:/b/b.vmx"\n'
        'cloneOf0 = "C:/orig/orig.vmx"\n'
    )
    assert info.snapshots[0].clones == ("C:/a/a.vmx", "C:/b/b.vmx")
    assert info.clone_of == ("C:/orig/orig.vmx",)


# ---------- VMware-backend ----------


async def test_linked_clone(cloning, vm_dir: Path) -> None:
    backend, vmrun, mock = cloning
    target = _clone_target(vm_dir)

    detail = await backend.clone_vm(KALI, "Kloon", CloneType.LINKED, "2")

    assert vmrun.calls[-1] == (
        "clone",
        str(vm_dir / "kali.vmx"),
        str(target),
        "linked",
        "-snapshot=basis/na update",
        "-cloneName=Kloon",
    )
    assert detail.id == CLONE
    assert detail.linked_clone_of == "Kali"
    assert detail.is_template is False
    # Eigen VNC-poort en -wachtwoord, alleen lokaal, oude sleutel weg.
    vmx = read_vmx(target)
    assert vmx["remotedisplay.vnc.port"] not in ("5901", None)
    assert vmx["remotedisplay.vnc.ip"] == "127.0.0.1"
    assert vmx["remotedisplay.vnc.password"] not in ("geheim12", "")
    assert "remotedisplay.vnc.key" not in vmx
    assert "templatevm" not in vmx
    assert list(target.parent.glob("*.vmm-backup-*"))  # ook hier eerst een backup
    # Het origineel is ongemoeid gebleven.
    assert read_vmx(vm_dir / "kali.vmx")["remotedisplay.vnc.port"] == "5901"


async def test_clone_registers_with_name_and_path(cloning, vm_dir: Path) -> None:
    backend, _, mock = cloning
    await backend.clone_vm(KALI, "Kloon", CloneType.LINKED, "1")
    request = next(c.request for c in mock.calls if c.request.url.path.endswith("/registration"))
    assert json.loads(request.content) == {"name": "Kloon", "path": str(_clone_target(vm_dir))}


async def test_clone_already_registered_is_ok(cloning, vm_dir: Path) -> None:
    # vmrun zet de kloon zelf al in de bibliotheek: registreren geeft dan code 147.
    backend, vmrun, mock = cloning
    kali = {"id": KALI, "path": str(vm_dir / "kali.vmx")}
    clone = {"id": CLONE, "path": str(_clone_target(vm_dir))}
    cloned = lambda: any(c[0] == "clone" for c in vmrun.calls)  # noqa: E731
    mock.get("/vms").mock(
        side_effect=lambda _: httpx.Response(200, json=[kali, clone] if cloned() else [kali])
    )
    mock.post("/vms/registration").respond(
        500, json={"Code": 147, "Message": "The virtual machine is already added"}
    )
    detail = await backend.clone_vm(KALI, "Kloon", CloneType.LINKED, "1")
    assert detail.id == CLONE


async def test_clone_registration_failure(cloning) -> None:
    backend, _, mock = cloning
    mock.post("/vms/registration").respond(500, json={"Code": 1, "Message": "kapot"})
    with pytest.raises(ActionFailed, match="registreren mislukte"):
        await backend.clone_vm(KALI, "Kloon", CloneType.LINKED, "1")


async def test_full_clone_from_snapshot(cloning, vm_dir: Path) -> None:
    backend, vmrun, _ = cloning
    detail = await backend.clone_vm(KALI, "Volledig", CloneType.FULL, "1")
    assert vmrun.calls[-1][3:] == ("full", "-snapshot=basis", "-cloneName=Volledig")
    assert detail.linked_clone_of is None


async def test_clone_refusals(cloning, vm_dir: Path) -> None:
    backend, vmrun, _ = cloning
    with pytest.raises(ActionNotAllowed, match="snapshot nodig"):
        await backend.clone_vm(KALI, "K", CloneType.LINKED, None)
    with pytest.raises(ActionNotAllowed, match="uit"):  # Kali draait
        await backend.clone_vm(KALI, "K", CloneType.FULL, None)
    with pytest.raises(ActionNotAllowed, match="bestaat al een VM"):
        await backend.clone_vm(KALI, "ROUTER", CloneType.LINKED, "1")
    (vm_dir.parent / "Bezet").mkdir()
    with pytest.raises(ActionNotAllowed, match="bestaat al"):
        await backend.clone_vm(KALI, "Bezet", CloneType.LINKED, "1")
    with pytest.raises(ActionNotAllowed, match="'/'"):
        await backend.clone_vm(KALI, "K", CloneType.LINKED, "3")
    with pytest.raises(SnapshotNotFound):
        await backend.clone_vm(KALI, "K", CloneType.LINKED, "99")
    with pytest.raises(ActionNotAllowed, match="Versleutelde"):
        await backend.clone_vm(ENC, "K", CloneType.FULL, None)
    assert not [c for c in vmrun.calls if c[0] == "clone"]


async def test_snapshot_used_by_clone_cannot_be_deleted(cloning, vm_dir: Path) -> None:
    backend, vmrun, _ = cloning
    await backend.clone_vm(KALI, "Kloon", CloneType.LINKED, "1")

    snaps = (await backend.list_snapshots(KALI)).snapshots
    assert [s.used_by_clones for s in snaps] == [["Kloon"], [], []]
    with pytest.raises(ActionNotAllowed, match="gekoppelde klonen \\(Kloon\\)"):
        await backend.delete_snapshot(KALI, "1")
    # Een kind zonder klonen mag wel weg; met with_children vanaf de ouder niet.
    await backend.delete_snapshot(KALI, "2")
    assert vmrun.calls[-1][0] == "deleteSnapshot"


async def test_delete_with_children_checks_whole_subtree(backend_vmrun, mock_vmrest, vm_dir):
    backend, vmrun = backend_vmrun
    kind = vm_dir.parent / "Kind" / "Kind.vmx"
    kind.parent.mkdir()
    kind.write_text('displayName = "Kind"\n', encoding="utf-8")
    with (vm_dir / "kali.vmsd").open("a", encoding="utf-8") as f:
        f.write(f'snapshot1.clone0 = "{kind}"\n')
    with pytest.raises(ActionNotAllowed, match="Kind"):
        await backend.delete_snapshot(KALI, "1", with_children=True)
    assert not [c for c in vmrun.calls if c[0] == "deleteSnapshot"]


async def test_deleted_clone_no_longer_blocks(backend_vmrun, mock_vmrest, vm_dir):
    """VMware laat de kloonlink in de .vmsd staan als je de kloon verwijdert."""
    backend, vmrun = backend_vmrun
    with (vm_dir / "kali.vmsd").open("a", encoding="utf-8") as f:
        f.write(f'snapshot0.clone0 = "{vm_dir.parent / "Weg" / "Weg.vmx"}"\n')
    assert (await backend.list_snapshots(KALI)).snapshots[0].used_by_clones == []
    await backend.delete_snapshot(KALI, "1")
    assert vmrun.calls[-1][0] == "deleteSnapshot"


# ---------- template ----------


async def test_set_template(backend_vmrun, mock_vmrest, vm_dir: Path) -> None:
    backend, _ = backend_vmrun
    mock_vmrest.get(f"/vms/{ROUTER}/power").respond(json={"power_state": "poweredOff"})

    detail = await backend.set_template(ROUTER, True)
    assert detail.is_template
    assert read_vmx(vm_dir / "router.vmx")["templatevm"] == "TRUE"
    assert next(v for v in await backend.list_vms() if v.id == ROUTER).is_template

    detail = await backend.set_template(ROUTER, False)
    assert not detail.is_template
    assert "templatevm" not in read_vmx(vm_dir / "router.vmx")


async def test_set_template_needs_vm_off(backend_vmrun, mock_vmrest) -> None:
    backend, _ = backend_vmrun
    with pytest.raises(ActionNotAllowed, match="uit staat"):
        await backend.set_template(KALI, True)


# ---------- API (nep-backend) ----------

KALI_URL = "/api/vms/FAKEKALI00001"


def _snapshot_ids(client: TestClient) -> list[str]:
    return [s["id"] for s in client.get(f"{KALI_URL}/snapshots").json()["snapshots"]]


def test_api_linked_clone(client: TestClient) -> None:
    first = _snapshot_ids(client)[0]
    r = client.post(
        f"{KALI_URL}/clone", json={"name": "Kali kloon", "type": "linked", "snapshot_id": first}
    )
    assert r.status_code == 201
    clone = r.json()
    assert clone["name"] == "Kali kloon"
    assert clone["linked_clone_of"] == "Kali - Attacker"
    assert clone["power_state"] == "off"
    assert clone["console"]["port"] != 5901  # niet dezelfde poort als het origineel
    assert client.get(f"/api/vms/{clone['id']}").status_code == 200

    snaps = client.get(f"{KALI_URL}/snapshots").json()["snapshots"]
    assert snaps[0]["used_by_clones"] == ["Kali kloon"]
    assert client.delete(f"{KALI_URL}/snapshots/{first}").status_code == 409


def test_api_clone_refusals(client: TestClient) -> None:
    assert client.post(f"{KALI_URL}/clone", json={"name": "x"}).status_code == 409  # geen snap
    r = client.post(f"{KALI_URL}/clone", json={"name": "x", "type": "full"})
    assert r.status_code == 409  # Kali draait
    first = _snapshot_ids(client)[0]
    r = client.post(f"{KALI_URL}/clone", json={"name": "pfsense", "snapshot_id": first})
    assert r.status_code == 409  # naam bestaat al
    r = client.post(f"{KALI_URL}/clone", json={"name": "x", "snapshot_id": "999"})
    assert r.status_code == 404


@pytest.mark.parametrize(
    "name",
    ["", " x", "x ", "x.", "..", "../x", "a\\b", "a/b", "a:b", "a*b", "-x", ".x", "CON", "com1.vm"],
)
def test_api_clone_rejects_bad_names(client: TestClient, name: str) -> None:
    assert client.post(f"{KALI_URL}/clone", json={"name": name, "type": "full"}).status_code == 422


def test_api_clone_rejects_bad_snapshot_id(client: TestClient) -> None:
    r = client.post(f"{KALI_URL}/clone", json={"name": "x", "snapshot_id": "../1"})
    assert r.status_code == 422


def test_api_template(client: TestClient) -> None:
    url = "/api/vms/FAKEWIN110001/template"
    assert client.put(url, json={"template": True, "confirm": False}).status_code == 409
    r = client.put(url, json={"template": True, "confirm": True})
    assert r.status_code == 200 and r.json()["is_template"] is True
    listed = {v["id"]: v for v in client.get("/api/vms").json()}
    assert listed["FAKEWIN110001"]["is_template"] is True
    # Draaiende VM: niet wijzigen.
    r = client.put(f"{KALI_URL}/template", json={"template": True, "confirm": True})
    assert r.status_code == 409


def test_api_full_clone_of_off_vm(client: TestClient) -> None:
    r = client.post("/api/vms/FAKEWIN110001/clone", json={"name": "Win kopie", "type": "full"})
    assert r.status_code == 201
    assert r.json()["linked_clone_of"] is None


# ---------- verwijderen ----------


def _router_off(mock) -> None:
    mock.get(f"/vms/{ROUTER}/power").respond(json={"power_state": "poweredOff"})


def _fake_vmware_delete(mock, vmx: Path):
    """vmrest DELETE: VMware wist de VM-bestanden, maar niet onze backups."""

    def delete(_: httpx.Request) -> httpx.Response:
        vmx.unlink()
        return httpx.Response(204)

    return mock.delete(f"/vms/{ROUTER}").mock(side_effect=delete)


async def test_delete_vm_cleans_up_only_our_backups(backend_vmrun, mock_vmrest, vm_dir) -> None:
    backend, _ = backend_vmrun
    _router_off(mock_vmrest)
    route = _fake_vmware_delete(mock_vmrest, vm_dir / "router.vmx")
    (vm_dir / "router.vmx.vmm-backup-20261207-120000").write_text("x")
    (vm_dir / "kali.vmx.vmm-backup-20261207-120000").write_text("x")

    await backend.delete_vm(ROUTER)

    assert route.called
    assert not (vm_dir / "router.vmx.vmm-backup-20261207-120000").exists()
    assert (vm_dir / "kali.vmx.vmm-backup-20261207-120000").exists()  # van een andere VM
    assert vm_dir.is_dir()  # niet leeg: blijft staan


async def test_delete_vm_refusals(backend_vmrun, mock_vmrest, vm_dir) -> None:
    backend, _ = backend_vmrun
    route = mock_vmrest.delete(url__regex=r"/vms/.*").respond(204)
    with pytest.raises(ActionNotAllowed, match="uit"):
        await backend.delete_vm(KALI)  # draait
    with pytest.raises(ActionNotAllowed, match="Versleutelde"):
        await backend.delete_vm(ENC)

    _router_off(mock_vmrest)
    with (vm_dir / "router.vmx").open("a", encoding="utf-8") as f:
        f.write('templateVM = "TRUE"\n')
    with pytest.raises(ActionNotAllowed, match="Template"):
        await backend.delete_vm(ROUTER)

    write_vmx_text = (vm_dir / "router.vmx").read_text(encoding="utf-8")
    (vm_dir / "router.vmx").write_text(write_vmx_text.replace('templateVM = "TRUE"\n', ""))
    clone = vm_dir.parent / "Kind" / "Kind.vmx"
    clone.parent.mkdir()
    clone.write_text("", encoding="utf-8")
    (vm_dir / "router.vmsd").write_text(f'snapshot0.uid = "1"\nsnapshot0.clone0 = "{clone}"\n')
    with pytest.raises(ActionNotAllowed, match=r"klonen hebben deze VM nodig \(Kind\)"):
        await backend.delete_vm(ROUTER)
    assert (await backend.get_vm(ROUTER)).linked_clones == ["Kind"]
    assert not route.called


async def test_delete_vm_vmrest_error(backend_vmrun, mock_vmrest) -> None:
    backend, _ = backend_vmrun
    _router_off(mock_vmrest)
    mock_vmrest.delete(f"/vms/{ROUTER}").respond(500, json={"Code": 1, "Message": "in gebruik"})
    with pytest.raises(ActionFailed, match="in gebruik"):
        await backend.delete_vm(ROUTER)


def test_remove_leftovers(tmp_path: Path) -> None:
    from app.hypervisor.vmware.backend import _remove_leftovers

    folder = tmp_path / "VM [1]"  # glob-tekens in de naam mogen niets anders raken
    folder.mkdir()
    vmx = folder / "VM [1].vmx"
    vmx.write_text("")
    (folder / "VM [1].vmx.vmm-backup-1").write_text("")
    _remove_leftovers(vmx)  # .vmx bestaat nog: niets aanraken
    assert (folder / "VM [1].vmx.vmm-backup-1").exists()
    vmx.unlink()
    _remove_leftovers(vmx)
    assert not folder.exists()


async def test_source_lists_its_linked_clones(cloning) -> None:
    backend, _, _ = cloning
    await backend.clone_vm(KALI, "Kloon", CloneType.LINKED, "1")
    assert (await backend.get_vm(KALI)).linked_clones == ["Kloon"]


def test_api_delete_vm(client: TestClient) -> None:
    win = "/api/vms/FAKEWIN110001"
    assert client.delete(win).status_code == 409  # geen confirm
    assert client.delete(f"{KALI_URL}?confirm=true").status_code == 409  # draait
    assert client.delete(f"{win}?confirm=true").status_code == 204
    assert client.get(win).status_code == 404
    assert client.delete(f"{win}?confirm=true").status_code == 404


def test_api_delete_clone_frees_source(client: TestClient) -> None:
    win = "/api/vms/FAKEWIN110001"
    client.post(f"{win}/snapshots", json={"name": "basis"})
    sid = client.get(f"{win}/snapshots").json()["snapshots"][0]["id"]
    clone = client.post(f"{win}/clone", json={"name": "Win kloon", "snapshot_id": sid}).json()

    assert client.get(win).json()["linked_clones"] == ["Win kloon"]
    assert client.delete(f"{win}?confirm=true").status_code == 409
    assert client.delete(f"/api/vms/{clone['id']}?confirm=true").status_code == 204
    assert client.get(win).json()["linked_clones"] == []
    assert client.get(f"{win}/snapshots").json()["snapshots"][0]["used_by_clones"] == []
    assert client.delete(f"{win}?confirm=true").status_code == 204
