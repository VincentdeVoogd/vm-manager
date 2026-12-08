"""Async httpx-client voor vmrest (de REST API van VMware Workstation Pro).

Antwoorden worden gevalideerd naar kleine interne modellen (``Vmrest*``); die gaan nooit
rechtstreeks naar de frontend. Controleer velden tegen de API Explorer van je versie
(vmrest serveert die zelf op http://127.0.0.1:8697).
"""

from __future__ import annotations

import json
import logging
from enum import StrEnum

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.hypervisor.base import HypervisorError, HypervisorUnavailable, VMNotFound

log = logging.getLogger(__name__)

ACCEPT = "application/vnd.vmware.vmw.rest-v1+json"


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class VmrestVM(_Model):
    id: str
    path: str


class VmrestPower(_Model):
    power_state: str


class VmrestVmnet(_Model):
    name: str
    type: str
    dhcp: bool = False
    subnet: str | None = None
    mask: str | None = None

    @field_validator("dhcp", mode="before")
    @classmethod
    def _str_bool(cls, v: object) -> object:
        # vmrest geeft "true"/"false" als string terug.
        return v.strip().lower() == "true" if isinstance(v, str) else v


class VmrestVmnets(_Model):
    vmnets: list[VmrestVmnet] = []


class VmrestNic(_Model):
    index: int  # vmrest telt vanaf 1, en niet per se gelijk aan ethernetN: koppel op MAC
    type: str
    vmnet: str | None = None
    mac_address: str | None = Field(default=None, alias="macAddress")


class VmrestNics(_Model):
    nics: list[VmrestNic] = []


class VmrestMacToIp(_Model):
    mac: str
    ip: str


class VmrestMacToIps(_Model):
    mactoips: list[VmrestMacToIp] = []


class VmrestNicIp(_Model):
    mac: str
    ip: list[str] = []


class VmrestNicIps(_Model):
    nics: list[VmrestNicIp] = Field(default_factory=list)


class AuthCheck(StrEnum):
    OK = "ok"
    UNAUTHORIZED = "unauthorized"  # vmrest draait, maar weigert gebruiker/wachtwoord
    UNREACHABLE = "unreachable"  # vmrest draait niet (of niet op deze poort)


class VmrestError(HypervisorError):
    """Fout van vmrest, met VMware's eigen code en bericht (bv. 110 = VM versleuteld)."""

    def __init__(self, message: str, code: int | None = None) -> None:
        super().__init__(message)
        self.code = code

    @classmethod
    def from_response(cls, response: httpx.Response, what: str) -> VmrestError:
        code, msg = None, None
        try:
            body = response.json()
            code, msg = body.get("Code"), body.get("Message")
        except (ValueError, AttributeError):
            pass
        text = f"vmrest gaf fout {response.status_code} op {what}"
        return cls(f"{text}: {msg}" if msg else text, code if isinstance(code, int) else None)


# vmrest-code voor "The virtual machine is encrypted, please provide password for it."
VMREST_CODE_ENCRYPTED = 110
VMREST_CODE_ALREADY_REGISTERED = 147  # "VM already added" (gemeten, vmrest 1.3.1)


class VmrestClient:
    def __init__(
        self,
        base_url: str,
        credentials: tuple[str, str] | None,
        timeout: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.user: str | None = credentials[0] if credentials else None
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            auth=credentials,
            headers={"Accept": ACCEPT},
            timeout=timeout,
            transport=transport,
        )

    async def close(self) -> None:
        await self._client.aclose()

    def set_credentials(self, credentials: tuple[str, str]) -> None:
        """Andere gebruiker/wachtwoord gebruiken (na het instelscherm), zonder herstart."""
        self._client.auth = httpx.BasicAuth(*credentials)
        self.user = credentials[0]

    async def check_auth(self, credentials: tuple[str, str] | None = None) -> AuthCheck:
        """Draait vmrest, en worden deze (of de huidige) gegevens aanvaard?"""
        extra: dict[str, object] = {}
        if credentials is not None:
            extra["auth"] = httpx.BasicAuth(*credentials)
        try:
            response = await self._client.get("/vms", **extra)  # type: ignore[arg-type]
        except (httpx.TransportError, httpx.TimeoutException):
            return AuthCheck.UNREACHABLE
        if response.status_code == 401:
            return AuthCheck.UNAUTHORIZED
        return AuthCheck.OK

    async def _request(
        self,
        method: str,
        path: str,
        *,
        vm_id: str | None = None,
        content: str | None = None,
        timeout: float | None = None,
    ) -> object:
        extra: dict[str, object] = {}
        if content is not None:
            extra["content"] = content
            extra["headers"] = {"Content-Type": ACCEPT}
        if timeout is not None:
            extra["timeout"] = timeout
        try:
            response = await self._client.request(method, path, **extra)  # type: ignore[arg-type]
        except httpx.TimeoutException as exc:
            raise HypervisorError(f"vmrest antwoordde niet op tijd ({method} {path})") from exc
        except httpx.TransportError as exc:
            raise HypervisorUnavailable(
                "vmrest is niet bereikbaar. Start 'vmrest.exe' "
                "(eenmalig instellen met 'vmrest -C')."
            ) from exc
        if response.status_code == 401:
            raise HypervisorUnavailable(
                "vmrest weigert de credentials (401). Controleer gebruiker/wachtwoord."
            )
        if response.status_code == 404 and vm_id is not None:
            raise VMNotFound(vm_id)
        if response.is_error:
            # Bericht van vmrest wel loggen (helpt debuggen), maar nooit de credentials.
            log.debug("vmrest %s → %s: %s", path, response.status_code, response.text[:300])
            raise VmrestError.from_response(response, f"{method} {path}")
        return response.json() if response.content else None

    async def _get(self, path: str, *, vm_id: str | None = None) -> object:
        return await self._request("GET", path, vm_id=vm_id)

    async def ping(self) -> bool:
        try:
            await self._get("/vms")
        except HypervisorError:
            return False
        return True

    async def list_vms(self) -> list[VmrestVM]:
        data = await self._get("/vms")
        return [VmrestVM.model_validate(item) for item in data or []]  # type: ignore[union-attr]

    async def get_power(self, vm_id: str) -> VmrestPower:
        return VmrestPower.model_validate(await self._get(f"/vms/{vm_id}/power", vm_id=vm_id))

    async def get_nic_ips(self, vm_id: str) -> VmrestNicIps:
        """IP's per adapter; werkt alleen als VMware Tools draait (anders HypervisorError)."""
        return VmrestNicIps.model_validate(await self._get(f"/vms/{vm_id}/nicips", vm_id=vm_id))

    async def list_vmnets(self) -> list[VmrestVmnet]:
        return VmrestVmnets.model_validate(await self._get("/vmnet")).vmnets

    async def get_mac_to_ip(self, vmnet: str) -> list[VmrestMacToIp]:
        return VmrestMacToIps.model_validate(await self._get(f"/vmnet/{vmnet}/mactoip")).mactoips

    async def list_nics(self, vm_id: str) -> list[VmrestNic]:
        data = await self._get(f"/vms/{vm_id}/nic", vm_id=vm_id)
        return VmrestNics.model_validate(data).nics

    async def update_nic(self, vm_id: str, index: int, kind: str, vmnet: str) -> None:
        """PUT /vms/{id}/nic/{index}: werkt ook terwijl de VM draait (VMware verbindt de
        adapter dan na enkele seconden opnieuw). ``vmnet`` alleen bij custom, anders leeg."""
        await self._request(
            "PUT",
            f"/vms/{vm_id}/nic/{index}",
            vm_id=vm_id,
            content=json.dumps({"type": kind, "vmnet": vmnet}),
        )

    async def set_power(self, vm_id: str, operation: str) -> VmrestPower:
        """PUT /vms/{id}/power met als body: on, off, shutdown, suspend, pause of unpause.

        Aan/uit kan even duren (shutdown wacht op het gast-OS), dus een ruimere timeout.
        """
        data = await self._request(
            "PUT", f"/vms/{vm_id}/power", vm_id=vm_id, content=operation, timeout=180.0
        )
        return VmrestPower.model_validate(data)

    async def delete_vm(self, vm_id: str) -> None:
        """DELETE /vms/{id}: haalt de VM uit de bibliotheek én wist zijn bestanden
        (gemeten, vmrest 1.3.1: 204 en de map is leeg op onze eigen backups na)."""
        await self._request("DELETE", f"/vms/{vm_id}", vm_id=vm_id, timeout=300.0)

    async def register_vm(self, name: str, vmx: str) -> None:
        """POST /vms/registration: VM toevoegen aan de bibliotheek van Workstation (en dus
        aan GET /vms). Staat hij er al in (code 147), dan is dat ook goed."""
        try:
            await self._request(
                "POST", "/vms/registration", content=json.dumps({"name": name, "path": vmx})
            )
        except VmrestError as exc:
            if exc.code != VMREST_CODE_ALREADY_REGISTERED:
                raise
