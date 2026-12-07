"""Informatie over de host-pc: naam, OS en fysieke netwerkadapters."""

from __future__ import annotations

import platform
import socket

import psutil

from app.models import HostAdapter

_VIRTUAL_HINTS = ("vmware", "vmnet", "loopback", "vethernet", "virtualbox", "hyper-v")


def _is_virtual(name: str) -> bool:
    lowered = name.lower()
    return any(hint in lowered for hint in _VIRTUAL_HINTS)


def host_adapters() -> list[HostAdapter]:
    addrs = psutil.net_if_addrs()
    stats = psutil.net_if_stats()
    result: list[HostAdapter] = []
    for name, entries in addrs.items():
        ipv4 = [e.address for e in entries if e.family == socket.AF_INET]
        mac = next((e.address for e in entries if e.family == psutil.AF_LINK), None)
        if not ipv4 and not mac:
            continue
        stat = stats.get(name)
        result.append(
            HostAdapter(
                name=name,
                ipv4=ipv4,
                mac=mac.replace("-", ":").lower() if mac else None,
                is_up=bool(stat and stat.isup),
                is_virtual=_is_virtual(name),
            )
        )
    # Fysieke, actieve adapters eerst: die zijn het interessantst (bridged hangt eraan).
    result.sort(key=lambda a: (a.is_virtual, not a.is_up, a.name.lower()))
    return result


def host_basics() -> tuple[str, str]:
    return socket.gethostname(), f"{platform.system()} {platform.release()}"
