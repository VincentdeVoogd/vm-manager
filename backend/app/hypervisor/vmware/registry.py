"""VMnet-configuratie uit het Windows-register (alleen lezen).

De Virtual Network Editor bewaart per VMnet een subnet en naam in
``HKLM\\SOFTWARE\\VMware, Inc.\\VMnetLib\\VMnetConfig\\vmnetN``, ook voor VMnets zonder
host-adapter of DHCP (die kent vmrest niet). Een gewone gebruiker mag dit lezen.

Gemeten (WS 26.0.1)::

    vmnet11: DisplayName="192.168.3.0            ", IPSubnetAddress=192.168.3.0,
             IPSubnetMask=255.255.255.0
    vmnet1:  IPSubnetAddress=192.168.163.0   (geen masker → /24, standaard van VMware)
"""

from __future__ import annotations

import contextlib
import ipaddress
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass

REG_PATH = r"SOFTWARE\VMware, Inc.\VMnetLib\VMnetConfig"
_VMNET_RE = re.compile(r"^vmnet(\d{1,3})$", re.IGNORECASE)
DEFAULT_MASK = "255.255.255.0"


@dataclass(frozen=True)
class RegistryVmnet:
    id: str  # "vmnet11"
    display_name: str | None
    subnet: ipaddress.IPv4Network | None
    nat: bool = False  # NAT-service op dit VMnet (subsleutel NAT, UseNAT=1)


def parse_vmnets(keys: Mapping[str, Mapping[str, object]]) -> dict[str, RegistryVmnet]:
    """{sleutelnaam: {waardenaam: waarde}} → VMnets. Ongeldige waarden worden None."""
    result: dict[str, RegistryVmnet] = {}
    for key, values in keys.items():
        if not _VMNET_RE.match(key):
            continue
        vmnet = key.lower()
        subnet = None
        address = values.get("IPSubnetAddress")
        if isinstance(address, str) and address.strip():
            mask = values.get("IPSubnetMask")
            mask = mask.strip() if isinstance(mask, str) and mask.strip() else DEFAULT_MASK
            try:
                subnet = ipaddress.IPv4Network(f"{address.strip()}/{mask}", strict=False)
            except ValueError:
                subnet = None
        name = values.get("DisplayName")
        name = name.strip() if isinstance(name, str) and name.strip() else None
        nat = values.get("NAT.UseNAT") in (1, "1")
        result[vmnet] = RegistryVmnet(id=vmnet, display_name=name, subnet=subnet, nat=nat)
    return result


def read_vmnets() -> dict[str, RegistryVmnet]:
    """Lees het register; leeg als het er niet is (geen Windows, geen Workstation)."""
    if sys.platform != "win32":
        return {}
    import winreg

    keys: dict[str, dict[str, object]] = {}
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, REG_PATH)
    except OSError:
        return {}
    with root:
        i = 0
        while True:
            try:
                name = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            try:
                with winreg.OpenKey(root, name) as sub:
                    values: dict[str, object] = {}
                    j = 0
                    while True:
                        try:
                            vname, vdata, _ = winreg.EnumValue(sub, j)
                        except OSError:
                            break
                        values[vname] = vdata
                        j += 1
                    with contextlib.suppress(OSError), winreg.OpenKey(sub, "NAT") as nat_key:
                        values["NAT.UseNAT"] = winreg.QueryValueEx(nat_key, "UseNAT")[0]
                    keys[name] = values
            except OSError:
                continue
    return parse_vmnets(keys)
