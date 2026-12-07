"""Instelscherm: is de backend klaar, en vmrest-gegevens instellen."""

from __future__ import annotations

from fastapi import APIRouter

from app.models import SetupStatus, VmrestCredentials
from app.routers.deps import Backend

router = APIRouter(prefix="/setup", tags=["setup"])


@router.get("")
async def get_setup(backend: Backend) -> SetupStatus:
    return await backend.setup_status()


@router.put("/vmrest")
async def set_vmrest(body: VmrestCredentials, backend: Backend) -> SetupStatus:
    """Test de gegevens tegen vmrest; alleen als ze kloppen worden ze gebruikt en bewaard
    (Windows Credential Manager). Het wachtwoord komt nooit terug in een antwoord of log."""
    return await backend.configure_vmrest(body.user, body.password.get_secret_value())
