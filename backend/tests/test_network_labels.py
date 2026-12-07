"""Zelfgekozen netwerknamen uit Workstation (ethernetN.displayName)."""

from __future__ import annotations

import pytest

from app.hypervisor.vmware.vmx import adapters_from_vmx
from app.models import Adapter, IpInfo, NetworkType, PowerState, VMDetail
from app.services.network_map import build_networks


@pytest.mark.parametrize(
    ("display_name", "label"),
    [
        ("192.168.3.0", "192.168.3.0"),
        ("Host only- 192.168.195.0", "Host only- 192.168.195.0"),
        ("foritgate", "foritgate"),
        ("VMnet3", None),  # zegt niets extra, en kan verouderd zijn
        ("vmnet11", None),
        ("NAT", None),
        ("Host-only", None),
        ("   ", None),
        (None, None),
    ],
)
def test_adapter_label(display_name: str | None, label: str | None) -> None:
    vmx = {"ethernet0.present": "TRUE", "ethernet0.connectiontype": "custom"}
    if display_name is not None:
        vmx["ethernet0.displayname"] = display_name
    assert adapters_from_vmx(vmx)[0].label == label


def _vm(name: str, *labels: str | None) -> VMDetail:
    return VMDetail(
        id=name.upper(),
        name=name,
        power_state=PowerState.OFF,
        path=f"C:/VMs/{name}.vmx",
        adapters=[
            Adapter(
                index=i,
                network_id="vmnet11",
                network_name="VMnet11",
                network_type=NetworkType.CUSTOM,
                mac=None,
                connected_at_power_on=True,
                ip=IpInfo(),
                label=label,
            )
            for i, label in enumerate(labels)
        ],
    )


def test_network_label_is_most_used() -> None:
    vms = [_vm("a", "192.168.3.0"), _vm("b", "192.168.3.0", None), _vm("c", "oud")]
    [net] = build_networks([], vms)
    assert net.label == "192.168.3.0"


def test_network_label_tie_is_alphabetical_and_none_without_labels() -> None:
    assert build_networks([], [_vm("a", "zeta"), _vm("b", "Alfa")])[0].label == "Alfa"
    assert build_networks([], [_vm("a", None)])[0].label is None
