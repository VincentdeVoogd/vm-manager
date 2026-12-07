from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from app.hypervisor.base import HypervisorBackend


def get_backend(request: Request) -> HypervisorBackend:
    return request.app.state.backend


Backend = Annotated[HypervisorBackend, Depends(get_backend)]
