from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path

from app.hypervisor.base import VM_ID_PATTERN
from app.models import VMDetail, VMSummary
from app.routers.deps import Backend

router = APIRouter(prefix="/vms", tags=["vms"])

VmId = Annotated[str, Path(pattern=VM_ID_PATTERN, description="vmrest-id van de VM")]


@router.get("")
async def list_vms(backend: Backend) -> list[VMSummary]:
    return await backend.list_vms()


@router.get("/{vm_id}")
async def get_vm(vm_id: VmId, backend: Backend) -> VMDetail:
    return await backend.get_vm(vm_id)
