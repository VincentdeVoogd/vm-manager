"""Bouwt de Netwerkkaart: één Network per VMnet/LAN segment, met de VM's die eraan hangen.

Gedeeld door alle backends, zodat de regels (internettoegang, bridged-waarschuwing,
sortering) op één plek staan.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from app.models import Network, NetworkMember, NetworkType, VMDetail

BRIDGED_WARNING = "VM's op dit netwerk zijn zichtbaar op je fysieke (thuis)netwerk en omgekeerd."

_TYPE_ORDER = [
    NetworkType.BRIDGED,
    NetworkType.NAT,
    NetworkType.HOST_ONLY,
    NetworkType.CUSTOM,
    NetworkType.LAN_SEGMENT,
]


@dataclass
class NetworkDef:
    id: str
    name: str
    type: NetworkType
    subnet: str | None = None
    netmask: str | None = None
    gateway: str | None = None
    dhcp: bool = False
    optional: bool = False  # alleen tonen als er een VM aan hangt


def _sort_key(net: Network) -> tuple[int, int, str]:
    match = re.search(r"(\d+)$", net.id)
    number = int(match.group(1)) if match and net.id.startswith("vmnet") else 999
    return _TYPE_ORDER.index(net.type), number, net.name.lower()


def build_networks(
    defs: list[NetworkDef], vms: list[VMDetail], *, include_unused: bool = True
) -> list[Network]:
    """Koppel de adapters van alle VM's aan netwerken.

    Netwerken die wel door een VM gebruikt worden maar niet in ``defs`` staan (bv. een
    VMnet zonder host-adapter of een LAN segment) worden automatisch toegevoegd.
    """
    networks: dict[str, Network] = {}

    def ensure(d: NetworkDef) -> Network:
        if d.id not in networks:
            networks[d.id] = Network(
                id=d.id,
                name=d.name,
                type=d.type,
                subnet=d.subnet,
                netmask=d.netmask,
                gateway=d.gateway,
                dhcp=d.dhcp,
                internet=d.type in (NetworkType.NAT, NetworkType.BRIDGED),
            )
        return networks[d.id]

    if include_unused:
        for d in defs:
            if not d.optional:
                ensure(d)
    defs_by_id = {d.id: d for d in defs}

    labels: dict[str, list[str]] = {}
    for vm in vms:
        for adapter in vm.adapters:
            if adapter.label:
                labels.setdefault(adapter.network_id, []).append(adapter.label)
            d = defs_by_id.get(adapter.network_id) or NetworkDef(
                id=adapter.network_id, name=adapter.network_name, type=adapter.network_type
            )
            ensure(d).vms.append(
                NetworkMember(
                    vm_id=vm.id,
                    vm_name=vm.name,
                    power_state=vm.power_state,
                    adapter_index=adapter.index,
                    mac=adapter.mac,
                    connected=adapter.connected_at_power_on,
                    ip=adapter.ip,
                )
            )

    for net in networks.values():
        # Een niet-verbonden adapter maakt de VM niet zichtbaar op het thuisnetwerk.
        if net.type == NetworkType.BRIDGED and any(m.connected for m in net.vms):
            net.warning = BRIDGED_WARNING
        net.vms.sort(key=lambda m: (m.vm_name.lower(), m.adapter_index))
        net.label = _majority(labels.get(net.id, []))

    return sorted(networks.values(), key=_sort_key)


def _majority(labels: list[str]) -> str | None:
    """Meest gebruikte naam; bij gelijkspel alfabetisch de eerste (voorspelbaar)."""
    if not labels:
        return None
    counts = Counter(labels)
    return min(counts, key=lambda name: (-counts[name], name.lower()))
