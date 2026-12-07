"""Lezen van .vmx-bestanden (``key = "value"``).

Sleutels zijn in VMware hoofdletterongevoelig (je ziet zowel ``displayName`` als
``displayname``), dus we bewaren ze in kleine letters.
Schrijven gebeurt alleen via ``write_vmx_keys``: altijd eerst een backup, regeleinden
(CRLF) blijven behouden, en het bestand wordt atomair vervangen.
"""

from __future__ import annotations

import ipaddress
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

_LINE_RE = re.compile(r'^\s*([^=#\s][^=]*?)\s*=\s*"(.*)"\s*$')
_ETH_RE = re.compile(r"^ethernet(\d+)\.present$")


def parse_vmx(text: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in text.splitlines():
        match = _LINE_RE.match(line)
        if match:
            result[match.group(1).strip().lower()] = match.group(2)
    return result


def read_vmx(path: Path) -> dict[str, str]:
    # .vmx is UTF-8 (sinds WS 7); errors="replace" zodat een rare byte niet alles breekt.
    return parse_vmx(path.read_text(encoding="utf-8", errors="replace"))


def _is_true(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in ("true", "1", "yes")


@dataclass(frozen=True)
class VmxAdapter:
    index: int
    connection_type: str  # bridged | nat | hostonly | custom | pvn
    vnet: str | None  # bv. "vmnet3" (lowercase), alleen bij custom
    pvn_id: str | None  # LAN segment-id, alleen bij pvn
    mac: str | None  # lowercase, met ':'
    start_connected: bool
    device: str | None


def adapters_from_vmx(vmx: dict[str, str]) -> list[VmxAdapter]:
    adapters: list[VmxAdapter] = []
    for key, value in vmx.items():
        match = _ETH_RE.match(key)
        if not match or not _is_true(value):
            continue
        n = int(match.group(1))
        p = f"ethernet{n}."
        mac = vmx.get(p + "address") or vmx.get(p + "generatedaddress")
        vnet = vmx.get(p + "vnet")
        adapters.append(
            VmxAdapter(
                index=n,
                # Ontbreekt connectionType, dan is de VMware-standaard "bridged".
                connection_type=vmx.get(p + "connectiontype", "bridged").lower(),
                vnet=vnet.lower() if vnet else None,
                pvn_id=vmx.get(p + "pvnid"),
                mac=mac.lower() if mac else None,
                start_connected=_is_true(vmx.get(p + "startconnected"), default=True),
                device=vmx.get(p + "virtualdev"),
            )
        )
    return sorted(adapters, key=lambda a: a.index)


def is_encrypted(vmx: dict[str, str]) -> bool:
    """Versleutelde VM's hebben een keySafe; de meeste config zit dan in encryption.data."""
    return "encryption.keysafe" in vmx


def guest_info(vmx: dict[str, str]) -> tuple[str | None, str | None, int | None, int | None]:
    """(displayName, guestOS, CPU's, geheugen in MB) uit de .vmx."""

    def as_int(key: str) -> int | None:
        try:
            return int(vmx[key])
        except (KeyError, ValueError):
            return None

    return vmx.get("displayname"), vmx.get("guestos"), as_int("numvcpus"), as_int("memsize")


def is_template(vmx: dict[str, str]) -> bool:
    """Template-modus van Workstation (VM Settings → Options → Advanced)."""
    return _is_true(vmx.get("templatevm"))


# ---------- Schrijven ----------

_KEY_RE = re.compile(r"^[A-Za-z0-9_.:]+$")
_KEY_OF_LINE_RE = re.compile(r"^\s*([^=#\s][^=]*?)\s*=")
_FORBIDDEN_IN_VALUE = ('"', "\r", "\n")


class VmxWriteError(ValueError):
    """Ongeldige sleutel/waarde of het bestand kon niet veilig geschreven worden."""


def _validate(key: str, value: str | None) -> None:
    if not _KEY_RE.fullmatch(key):
        raise VmxWriteError(f"Ongeldige .vmx-sleutel: {key!r}")
    # Geen aanhalingstekens of regeleinden: die zouden extra sleutels kunnen injecteren.
    if value is not None and (
        any(c in value for c in _FORBIDDEN_IN_VALUE) or not value.isprintable()
    ):
        raise VmxWriteError(f"Ongeldige waarde voor {key}")


def update_vmx_text(text: str, updates: dict[str, str | None]) -> str:
    """Pas sleutels aan in de tekst van een .vmx. ``None`` = sleutel verwijderen.

    Bestaande regels worden op hun plek vervangen (hoofdletterongevoelig), nieuwe sleutels
    komen achteraan. Het regeleinde van het bestand (CRLF of LF) blijft behouden.
    """
    for key, value in updates.items():
        _validate(key, value)
    # Elke regel houdt zijn eigen regeleinde (ook bij een gemengd CRLF/LF-bestand);
    # nieuwe regels krijgen het meest voorkomende.
    newline = "\r\n" if text.count("\r\n") * 2 >= text.count("\n") > 0 else "\n"
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith(("\r", "\n")):
        lines[-1] += newline

    wanted = {k.lower(): (k, v) for k, v in updates.items()}
    done: set[str] = set()
    result: list[str] = []
    for line in lines:
        content = line.rstrip("\r\n")
        ending = line[len(content) :]
        m = _KEY_OF_LINE_RE.match(content)
        lowered = m.group(1).strip().lower() if m else None
        if lowered is not None and lowered in wanted:
            key, value = wanted[lowered]
            if lowered not in done and value is not None:
                result.append(f'{key} = "{value}"{ending}')
            done.add(lowered)  # dubbele regels van dezelfde sleutel vallen weg
            continue
        result.append(line)
    for lowered, (key, value) in wanted.items():
        if lowered not in done and value is not None:
            result.append(f'{key} = "{value}"{newline}')
    return "".join(result)


def _reserve_backup_path(path: Path, now: datetime) -> Path:
    """Unieke backupnaam, exclusief aangemaakt: twee wijzigingen in dezelfde seconde mogen
    elkaars backup niet overschrijven (anders is de oorspronkelijke versie weg)."""
    stamp = now.strftime("%Y%m%d-%H%M%S")
    for n in range(1000):
        suffix = f"-{n}" if n else ""
        candidate = path.with_name(f"{path.name}.vmm-backup-{stamp}{suffix}")
        try:
            with candidate.open("xb"):
                return candidate
        except FileExistsError:
            continue
    raise VmxWriteError("Kon geen unieke backupnaam maken")


def write_vmx_keys(
    path: Path, updates: dict[str, str | None], *, now: datetime | None = None
) -> Path:
    """Schrijf sleutels naar een .vmx. Maakt eerst een backup en geeft dat pad terug.

    Alleen aanroepen terwijl de VM uit staat (controleert de backend vooraf).
    """
    if path.suffix.lower() != ".vmx":
        raise VmxWriteError("Alleen .vmx-bestanden mogen geschreven worden")
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        # Liever niets schrijven dan een bestand met rare tekens beschadigen.
        raise VmxWriteError("De .vmx is geen geldige UTF-8; niets gewijzigd") from exc
    new_text = update_vmx_text(text, updates)

    backup = _reserve_backup_path(path, now or datetime.now())
    shutil.copy2(path, backup)

    # Atomair: eerst naar een tijdelijk bestand in dezelfde map, dan os.replace.
    fd, tmp = tempfile.mkstemp(prefix=".vmm-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(new_text.encode("utf-8"))
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return backup


# ---------- VNC ----------


@dataclass(frozen=True)
class VncConfig:
    enabled: bool
    port: int | None
    ip: str | None
    password: str | None  # leesbaar wachtwoord, als het in de .vmx staat
    has_key: bool  # versluierd wachtwoord (vnc.key) dat VMware er zelf bij zet

    @property
    def local_only(self) -> bool:
        """Zonder vnc.ip luistert VMware op 0.0.0.0 én [::] (gemeten, WS 26.0.1)."""
        if not self.ip:
            return False
        try:
            return ipaddress.ip_address(self.ip).is_loopback
        except ValueError:
            return False


def vnc_config(vmx: dict[str, str]) -> VncConfig:
    port_raw = vmx.get("remotedisplay.vnc.port")
    try:
        port = int(port_raw) if port_raw else None
    except ValueError:
        port = None
    return VncConfig(
        enabled=_is_true(vmx.get("remotedisplay.vnc.enabled")),
        port=port,
        ip=vmx.get("remotedisplay.vnc.ip"),
        password=vmx.get("remotedisplay.vnc.password") or None,
        has_key="remotedisplay.vnc.key" in vmx,
    )
