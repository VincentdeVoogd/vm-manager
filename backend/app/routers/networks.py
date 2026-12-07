from __future__ import annotations

from fastapi import APIRouter

from app.models import Network
from app.routers.deps import Backend

router = APIRouter(prefix="/networks", tags=["networks"])


@router.get("")
async def list_networks(backend: Backend) -> list[Network]:
    return await backend.list_networks()
