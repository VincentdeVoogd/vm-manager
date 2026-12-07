"""Klonen en template-modus."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Body, HTTPException, status

from app.models import CloneRequest, TemplateRequest, VMDetail
from app.routers.deps import Backend
from app.routers.vms import VmId

router = APIRouter(prefix="/vms/{vm_id}", tags=["klonen"])

_RESPONSES: dict[int | str, dict[str, str]] = {
    404: {"description": "VM of snapshot onbekend"},
    409: {"description": "Niet mogelijk (bv. VM staat aan, naam bestaat al) of vmrun weigerde"},
}


@router.post("/clone", status_code=status.HTTP_201_CREATED, responses=_RESPONSES)
async def clone_vm(
    vm_id: VmId, body: Annotated[CloneRequest, Body()], backend: Backend
) -> VMDetail:
    """Maakt een kloon naast het origineel (``<map>/<naam>/<naam>.vmx``) en registreert hem.

    - ``linked``: deelt de schijf van de gekozen snapshot; snel en klein, maar die snapshot
      kan daarna niet meer verwijderd worden.
    - ``full``: volledige kopie; duurt langer (hele schijf kopiëren).
    """
    return await backend.clone_vm(vm_id, body.name, body.type, body.snapshot_id)


@router.put("/template", responses=_RESPONSES)
async def set_template(
    vm_id: VmId, body: Annotated[TemplateRequest, Body()], backend: Backend
) -> VMDetail:
    """Template-modus aan/uit. Wijzigt de .vmx (met backup), dus alleen als de VM uit staat."""
    if not body.confirm:
        raise HTTPException(status.HTTP_409_CONFLICT, "Bevestiging (confirm: true) vereist")
    return await backend.set_template(vm_id, body.template)
