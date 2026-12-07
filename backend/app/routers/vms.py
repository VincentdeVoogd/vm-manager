from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Body, HTTPException, Path, Query, Response, status

from app.hypervisor.base import VM_ID_PATTERN
from app.models import PowerRequest, VMDetail, VMSettings, VMSummary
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


@router.get("/{vm_id}/settings")
async def get_settings(vm_id: VmId, backend: Backend) -> VMSettings:
    """CPU, geheugen, netwerkadapters en ISO."""
    return await backend.get_settings(vm_id)


@router.put(
    "/{vm_id}/settings",
    responses={409: {"description": "VM staat niet uit, versleuteld, of ongeldige keuze"}},
)
async def update_settings(vm_id: VmId, body: VMSettings, backend: Backend) -> VMDetail:
    """Wijzigt de .vmx (eerst een backup); alleen als de VM uit staat. Adapters die niet in
    de lijst staan, worden verwijderd; adapters zonder index worden toegevoegd."""
    return await backend.update_settings(vm_id, body)


@router.post(
    "/{vm_id}/tools/mount",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={409: {"description": "VM staat niet aan, of VMware weigerde"}},
)
async def mount_tools(vm_id: VmId, backend: Backend) -> Response:
    """Steekt de VMware Tools-cd in de draaiende VM (vmrun installTools)."""
    await backend.mount_tools(vm_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete(
    "/{vm_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    responses={
        404: {"description": "VM onbekend"},
        409: {"description": "Voorwaarde niet voldaan (aan, template, versleuteld, klonen)"},
    },
)
async def delete_vm(
    vm_id: VmId,
    backend: Backend,
    confirm: Annotated[bool, Query(description="Moet true zijn: kan niet ongedaan worden")] = False,
) -> Response:
    """Verwijdert de VM met al zijn bestanden. Voorwaarden: de VM staat uit, is geen
    template, is niet versleuteld en geen gekoppelde kloon heeft hem nodig."""
    if not confirm:
        raise HTTPException(status.HTTP_409_CONFLICT, "Bevestiging (confirm=true) vereist")
    await backend.delete_vm(vm_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
