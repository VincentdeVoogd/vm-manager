from __future__ import annotations

from fastapi import APIRouter

from app.models import HostInfo
from app.routers.deps import Backend

router = APIRouter(prefix="/host", tags=["host"])


@router.get("")
async def get_host(backend: Backend) -> HostInfo:
    return await backend.get_host_info()
