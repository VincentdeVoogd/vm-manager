"""Lezen van .vmx-bestanden (``key = "value"``).

Sleutels zijn in VMware hoofdletterongevoelig (je ziet zowel ``displayName`` als
``displayname``), dus we bewaren ze in kleine letters.
Schrijven (met backup) komt in mijlpaal 4 (VNC aanzetten).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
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
