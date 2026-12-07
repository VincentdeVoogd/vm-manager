from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Body, Path

from app.hypervisor.base import VM_ID_PATTERN
from app.models import PowerRequest, VMDetail, VMSummary
from app.routers.deps import Backend

router = APIRouter(prefix="/vms", tags=["vms"])

VmId = Annotated[str, Path(pattern=VM_ID_PATTERN, description="vmrest-id van de VM")]


@router.get("")
async def list_vms(backend: Backend) -> list[VMSummary]:
    return await backend.list_vms()


@router.get("/{vm_id}")
async def get_vm(vm_id: VmId, backend: Backend) -> VMDetail:
    return await backend.get_vm(vm_id)


@router.post(
    "/{vm_id}/power",
    responses={
        409: {"description": "Actie past niet bij de toestand, of VMware weigerde ze"},
        502: {"description": "vmrest/vmrun niet bereikbaar"},
    },
)
async def power(
    vm_id: VmId, request: Annotated[PowerRequest, Body()], backend: Backend
) -> VMSummary:
    """Start, netjes afsluiten, forceer uit, suspend, pauze of hervat. Geeft de nieuwe status."""
    return await backend.power(vm_id, request.action, gui=request.gui)
