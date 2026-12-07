"""Instellingen van de backend.

Alles komt uit environment-variabelen (prefix ``VMM_``), behalve ``HYPERVISOR`` dat ook
zonder prefix mag (zoals in CLAUDE.md: ``HYPERVISOR=fake``).
Geheimen (vmrest-wachtwoord) staan nooit in de repo: env of Windows Credential Manager.
"""

from __future__ import annotations

import os
import secrets
from functools import cached_property
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

KEYRING_SERVICE = "vm-manager-vmrest"


def _default_vmware_dir() -> Path:
    # Workstation 17.5+ installeert in "Program Files"; oudere versies in "Program Files (x86)".
    for base in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)")):
        if base:
            candidate = Path(base) / "VMware" / "VMware Workstation"
            if (candidate / "vmrun.exe").exists():
                return candidate
    return Path(r"C:\Program Files\VMware\VMware Workstation")


def _default_data_dir() -> Path:
    return Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "VMware"


def _default_app_dir() -> Path:
    return Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "VM Manager"


def _default_user_dir() -> Path:
    return Path(os.environ.get("APPDATA", str(Path.home()))) / "VMware"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="VMM_", env_file=".env", extra="ignore")

    hypervisor: Literal["vmware", "fake"] = Field(
        default="vmware", validation_alias=AliasChoices("HYPERVISOR", "VMM_HYPERVISOR")
    )

    # VMware-paden
    vmware_dir: Path = Field(default_factory=_default_vmware_dir)
    vmware_data_dir: Path = Field(default_factory=_default_data_dir)  # vmnetdhcp.*, vmnetnat.conf
    vmware_user_dir: Path = Field(default_factory=_default_user_dir)  # preferences.ini
    # Eigen bestanden per gebruiker (bv. de VNC-toetsentabel); nooit in ProgramData.
    app_data_dir: Path = Field(default_factory=_default_app_dir)

    # vmrest
    vmrest_url: str = "http://127.0.0.1:8697/api"
    vmrest_user: str | None = None
    vmrest_password: SecretStr | None = None
    vmrest_timeout: float = 10.0
    vmrest_autostart: bool = False
    vmrun_timeout: float = 120.0
    # Live status: hoe vaak de backend de VM-status ophaalt (alleen als er iemand kijkt).
    status_interval: float = Field(default=3.0, ge=0.5)
    # IPs lezen van de optionele IP-sniffer-service (named pipe). Uit = nooit proberen.
    ip_sniffer: bool = True

    # Beveiliging van de lokale API
    api_token: SecretStr | None = None
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]
    allowed_hosts: list[str] = ["127.0.0.1", "localhost", "testserver"]

    # Openen in de browser (desktop-app): map met de gebouwde frontend, en het adres van deze
    # backend (bv. http://127.0.0.1:51234). Beide leeg = uit.
    static_dir: Path | None = None
    public_origin: str | None = Field(default=None, pattern=r"^http://127\.0\.0\.1:\d{4,5}$")

    @property
    def vmrun_path(self) -> Path:
        return self.vmware_dir / "vmrun.exe"

    @property
    def vmrest_path(self) -> Path:
        return self.vmware_dir / "vmrest.exe"

    @cached_property
    def effective_api_token(self) -> str:
        """Token uit env, of een willekeurig token per opstart."""
        if self.api_token:
            return self.api_token.get_secret_value()
        return secrets.token_urlsafe(32)

    @property
    def vmrest_cfg_path(self) -> Path:
        """Hier bewaart 'vmrest -C' zijn (gehashte) gegevens."""
        return Path.home() / "vmrest.cfg"

    def vmrest_credentials(self) -> tuple[str, str] | None:
        """Gebruiker + wachtwoord voor vmrest: eerst env, dan Windows Credential Manager."""
        if self.vmrest_user and self.vmrest_password:
            return self.vmrest_user, self.vmrest_password.get_secret_value()
        try:
            import keyring

            cred = keyring.get_credential(KEYRING_SERVICE, self.vmrest_user)
        except Exception:  # noqa: BLE001 - keyring-backend kan ontbreken; dan geen credentials
            return None
        if cred is None:
            return None
        return cred.username, cred.password


def save_vmrest_credentials(user: str, password: str) -> None:
    """Bewaar in Windows Credential Manager (nooit in een bestand of log)."""
    import keyring

    keyring.set_password(KEYRING_SERVICE, user, password)
