"""FastAPI-app. Starten: ``uv run fastapi dev app/main.py`` (luistert op 127.0.0.1)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse

from app.config import Settings
from app.hypervisor.base import (
    ActionFailed,
    ActionNotAllowed,
    HypervisorBackend,
    HypervisorError,
    HypervisorUnavailable,
    SnapshotNotFound,
    VMNotFound,
)
from app.routers import clones, console, events, host, networks, snapshots, vms
from app.security import require_token
from app.services.console import TicketStore
from app.services.status import StatusMonitor

log = logging.getLogger("vm_manager")


def build_backend(settings: Settings) -> HypervisorBackend:
    if settings.hypervisor == "fake":
        from app.hypervisor.fake_backend import FakeBackend

        return FakeBackend()

    from app.hypervisor.vmware.backend import VMwareBackend
    from app.hypervisor.vmware.netconfig import VMwareNetConfig
    from app.hypervisor.vmware.registry import read_vmnets
    from app.hypervisor.vmware.vmrest import VmrestClient
    from app.hypervisor.vmware.vmrun import Vmrun
    from app.services.ip_sniffer import IpSnifferClient

    credentials = settings.vmrest_credentials()
    if credentials is None:
        log.warning(
            "Geen vmrest-credentials gevonden. Zet VMM_VMREST_USER/VMM_VMREST_PASSWORD "
            "of bewaar ze in Windows Credential Manager (service '%s').",
            "vm-manager-vmrest",
        )
    return VMwareBackend(
        VmrestClient(settings.vmrest_url, credentials, timeout=settings.vmrest_timeout),
        VMwareNetConfig(settings.vmware_data_dir, settings.vmware_user_dir, read_vmnets),
        Vmrun(settings.vmrun_path, timeout=settings.vmrun_timeout),
        sniffer=IpSnifferClient() if settings.ip_sniffer else None,
    )


def create_app(
    settings: Settings | None = None, backend: HypervisorBackend | None = None
) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.backend = backend or build_backend(settings)
        app.state.status_monitor = StatusMonitor(app.state.backend, settings.status_interval)
        vmrest_proc = None
        if settings.vmrest_autostart and settings.hypervisor == "vmware":
            from app.hypervisor.vmware.backend import VMwareBackend
            from app.hypervisor.vmware.process import ensure_vmrest_running

            if isinstance(app.state.backend, VMwareBackend):
                vmrest_proc = await ensure_vmrest_running(
                    app.state.backend.vmrest, settings.vmrest_path, settings.vmrest_url
                )
        if settings.api_token is None:
            # Bewust print i.p.v. logger: dit token is nodig voor de frontend in dev.
            print(f"\n  VM Manager API-token (deze sessie): {app.state.api_token}\n")  # noqa: T201
        try:
            yield
        finally:
            await app.state.status_monitor.close()
            await app.state.backend.close()
            if vmrest_proc is not None:
                vmrest_proc.terminate()

    app = FastAPI(title="VM Manager", version="0.1.0", lifespan=lifespan)
    app.state.api_token = settings.effective_api_token
    app.state.console_tickets = TicketStore()
    app.state.event_tickets = TicketStore()
    app.state.ws_allowed_origins = list(settings.cors_origins)
    if backend is not None:
        app.state.backend = backend

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.exception_handler(VMNotFound)
    @app.exception_handler(SnapshotNotFound)
    async def _not_found(_: Request, exc: HypervisorError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    @app.exception_handler(ActionNotAllowed)
    async def _not_allowed(_: Request, exc: ActionNotAllowed) -> JSONResponse:
        return JSONResponse(
            status_code=409, content={"detail": str(exc), "code": "action_not_allowed"}
        )

    @app.exception_handler(ActionFailed)
    async def _failed(_: Request, exc: ActionFailed) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": str(exc), "code": "action_failed"})

    @app.exception_handler(HypervisorError)
    async def _hypervisor_error(_: Request, exc: HypervisorError) -> JSONResponse:
        unavailable = isinstance(exc, HypervisorUnavailable)
        code = "hypervisor_unavailable" if unavailable else "hypervisor_error"
        return JSONResponse(status_code=502, content={"detail": str(exc), "code": code})

    @app.get("/health", tags=["meta"])
    async def health() -> dict[str, str]:
        """Zonder token: alleen of de backend leeft, geen gegevens."""
        return {"status": "ok"}

    api = APIRouter(prefix="/api", dependencies=[Depends(require_token)])
    api.include_router(vms.router)
    api.include_router(networks.router)
    api.include_router(host.router)
    api.include_router(console.router)
    api.include_router(snapshots.router)
    api.include_router(clones.router)
    api.include_router(events.router)
    app.include_router(api)
    app.include_router(console.ws_router)  # eigen controle: ticket + Origin
    app.include_router(events.ws_router)  # idem
    return app


app = create_app()
