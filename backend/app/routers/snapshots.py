"""Snapshots: tijdlijn lezen, aanmaken, terugzetten, verwijderen (via vmrun)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Body, HTTPException, Path, Query, status

from app.models import SNAPSHOT_ID_PATTERN, SnapshotCreate, SnapshotList, SnapshotRevert
from app.routers.deps import Backend
from app.routers.vms import VmId

router = APIRouter(prefix="/vms/{vm_id}/snapshots", tags=["snapshots"])

SnapshotId = Annotated[str, Path(pattern=SNAPSHOT_ID_PATTERN, description="uid uit de .vmsd")]

_RESPONSES: dict[int | str, dict[str, str]] = {
    404: {"description": "VM of snapshot onbekend"},
    409: {"description": "Niet mogelijk (bv. versleutelde VM, dubbele naam) of vmrun weigerde"},
}


@router.get("")
async def list_snapshots(vm_id: VmId, backend: Backend) -> SnapshotList:
    return await backend.list_snapshots(vm_id)


@router.post("", status_code=status.HTTP_201_CREATED, responses=_RESPONSES)
async def create_snapshot(
    vm_id: VmId, body: Annotated[SnapshotCreate, Body()], backend: Backend
) -> SnapshotList:
    """Maakt een snapshot. Staat de VM aan, dan neemt VMware ook het geheugen mee."""
    return await backend.create_snapshot(vm_id, body.name)


@router.post("/{snapshot_id}/revert", responses=_RESPONSES)
async def revert_snapshot(
    vm_id: VmId,
    snapshot_id: SnapshotId,
    body: Annotated[SnapshotRevert, Body()],
    backend: Backend,
) -> SnapshotList:
    """Zet de VM terug naar deze snapshot. De huidige toestand gaat verloren."""
    if not body.confirm:
        raise HTTPException(status.HTTP_409_CONFLICT, "Bevestiging (confirm: true) vereist")
    return await backend.revert_snapshot(vm_id, snapshot_id)


@router.delete("/{snapshot_id}", responses=_RESPONSES)
async def delete_snapshot(
    vm_id: VmId,
    snapshot_id: SnapshotId,
    backend: Backend,
    with_children: Annotated[bool, Query(description="Ook alle onderliggende snapshots")] = False,
) -> SnapshotList:
    return await backend.delete_snapshot(vm_id, snapshot_id, with_children=with_children)
