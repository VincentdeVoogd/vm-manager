"""VM-instellingen (CPU, geheugen, netwerkadapters, ISO) lezen uit en omzetten naar .vmx-sleutels.

Bewust zonder vmrest: vmrest maakt geen backup en kent geen LAN segments. Hier berekenen we
alleen *welke* sleutels veranderen; het schrijven (VM uit, backup eerst) doet de backend via
``write_vmx_keys``. Pure functies, dus makkelijk te testen.

Sleutels (VMware Workstation 17):
- ``numvcpus`` + ``cpuid.coresPerSocket``: we houden alles op één socket (Windows-gasten tellen
  sockets voor hun licentie; één socket met N kernen werkt altijd).
- ``memsize``: geheugen in MB (veelvoud van 4).
- ``ethernetN.*``: ``connectionType`` = bridged | nat | hostonly | custom (+ ``vnet``) |
  pvn (LAN segment, + ``pvnID``); ``startConnected``; ``virtualDev``; ``addressType``.
- cd-station: bv. ``sata0:1.deviceType`` = cdrom-image + ``fileName`` + ``startConnected``.
"""

from __future__ import annotations

import re

from app.hypervisor.vmware.vmx import adapters_from_vmx, guest_info
from app.models import AdapterSetting, VMSettings

MAX_ADAPTERS = 10
DEFAULT_NIC_DEVICE = "e1000e"
_CD_TYPES = ("cdrom-image", "cdrom-raw", "atapi-cdrom")
_CD_KEY_RE = re.compile(r"^((?:ide|sata|scsi|nvme)\d+:\d+)\.devicetype$")


class SettingsError(ValueError):
    """De gevraagde instellingen kunnen niet (bv. onbekend netwerk, geen cd-station)."""


def _is_true(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in ("true", "1", "yes")


def cd_device(vmx: dict[str, str]) -> str | None:
    """Eerste aanwezige cd-station, bv. 'sata0:1' (sleutels in de .vmx zijn lowercase)."""
    for key in sorted(vmx):
        m = _CD_KEY_RE.match(key)
        if m and vmx[key].lower() in _CD_TYPES and _is_true(vmx.get(f"{m.group(1)}.present")):
            return m.group(1)
    return None


def _network_id(connection_type: str, vnet: str | None, pvn_id: str | None, nat: str) -> str:
    match connection_type:
        case "bridged":
            return "vmnet0"
        case "nat":
            return nat
        case "hostonly":
            return "vmnet1"
        case "pvn":
            return f"lan:{pvn_id or '?'}"
        case _:
            return vnet or "vmnet0"


def settings_from_vmx(vmx: dict[str, str], nat_device: str = "vmnet8") -> VMSettings:
    _, _, cpus, memory = guest_info(vmx)
    adapters = [
        AdapterSetting(
            index=a.index,
            network_id=_network_id(a.connection_type, a.vnet, a.pvn_id, nat_device),
            connected_at_power_on=a.start_connected,
        )
        for a in adapters_from_vmx(vmx)
    ]
    cd = cd_device(vmx)
    iso = None
    if (
        cd
        and vmx.get(f"{cd}.devicetype", "").lower() == "cdrom-image"
        and _is_true(vmx.get(f"{cd}.startconnected"), default=True)
    ):
        iso = vmx.get(f"{cd}.filename") or None
    return VMSettings(
        cpus=cpus or 1,
        memory_mb=memory or 4,
        adapters=adapters,
        iso_path=iso,
        cd_available=cd is not None,
    )


def _connection(network_id: str, nat_device: str) -> dict[str, str | None]:
    """connectionType + vnet/pvnID voor een netwerk-id (de rest weg, anders blijft er een
    oude vnet of pvnID hangen)."""
    if network_id.startswith("lan:"):
        return {"connectionType": "pvn", "vnet": None, "pvnID": network_id.removeprefix("lan:")}
    if network_id == "vmnet0":
        kind, vnet = "bridged", None
    elif network_id == nat_device:
        kind, vnet = "nat", None
    elif network_id == "vmnet1":
        kind, vnet = "hostonly", None
    else:
        kind, vnet = "custom", "VMnet" + network_id.removeprefix("vmnet")
    return {"connectionType": kind, "vnet": vnet, "pvnID": None}


def settings_updates(
    vmx: dict[str, str],
    wanted: VMSettings,
    *,
    known_networks: set[str],
    nat_device: str = "vmnet8",
) -> dict[str, str | None]:
    """Sleutels die moeten veranderen (None = verwijderen). Leeg = niets te doen."""
    current = settings_from_vmx(vmx, nat_device)
    updates: dict[str, str | None] = {}

    # Alleen als het aantal verandert: een bestaande indeling (bv. 2 sockets x 2 kernen)
    # laten we anders met rust.
    if wanted.cpus != current.cpus:
        updates["numvcpus"] = str(wanted.cpus)
        updates["cpuid.coresPerSocket"] = str(wanted.cpus)
    if wanted.memory_mb != current.memory_mb:
        updates["memsize"] = str(wanted.memory_mb)

    updates |= _adapter_updates(vmx, current, wanted, known_networks, nat_device)
    updates |= _iso_updates(vmx, current, wanted)
    return updates


def _adapter_updates(
    vmx: dict[str, str],
    current: VMSettings,
    wanted: VMSettings,
    known_networks: set[str],
    nat_device: str,
) -> dict[str, str | None]:
    updates: dict[str, str | None] = {}
    existing = {a.index: a for a in current.adapters}
    for a in wanted.adapters:
        if a.network_id not in known_networks:
            raise SettingsError(f"Onbekend netwerk: {a.network_id}")
        if a.index is not None and a.index not in existing:
            raise SettingsError(f"Adapter {a.index + 1} bestaat niet (meer)")

    # Verwijderd: alle ethernetN.*-sleutels weg (zoals Workstation zelf doet).
    keep = {a.index for a in wanted.adapters if a.index is not None}
    for index in existing.keys() - keep:
        prefix = f"ethernet{index}."
        updates |= {key: None for key in vmx if key.startswith(prefix)}

    # Gewijzigd.
    for a in wanted.adapters:
        if a.index is None:
            continue
        old = existing[a.index]
        p = f"ethernet{a.index}."
        if a.network_id != old.network_id:
            updates |= {p + k: v for k, v in _connection(a.network_id, nat_device).items()}
            # Zelfgekozen netwerknaam hoort bij het oude netwerk.
            if p + "displayname" in vmx:
                updates[p + "displayName"] = None
        if a.connected_at_power_on != old.connected_at_power_on:
            updates[p + "startConnected"] = "TRUE" if a.connected_at_power_on else "FALSE"

    # Nieuw: eerste nummer dat nergens in de .vmx voorkomt (ook niet net verwijderd of
    # uitgeschakeld), zodat er geen oude sleutels van een andere adapter blijven meetellen.
    new = [a for a in wanted.adapters if a.index is None]
    if new:
        used = {int(m.group(1)) for k in vmx if (m := re.match(r"^ethernet(\d+)\.", k))}
        free = [n for n in range(MAX_ADAPTERS) if n not in used]
        if len(free) < len(new):
            raise SettingsError(f"Maximaal {MAX_ADAPTERS} netwerkadapters")
        device = next(
            (
                vmx[f"ethernet{i}.virtualdev"]
                for i in sorted(existing)
                if f"ethernet{i}.virtualdev" in vmx
            ),
            DEFAULT_NIC_DEVICE,
        )
        for a, n in zip(new, free, strict=False):
            p = f"ethernet{n}."
            updates |= {
                p + "present": "TRUE",
                p + "virtualDev": device,
                p + "addressType": "generated",  # MAC maakt VMware bij de volgende start
                p + "startConnected": "TRUE" if a.connected_at_power_on else "FALSE",
            }
            updates |= {
                p + k: v for k, v in _connection(a.network_id, nat_device).items() if v is not None
            }
    return updates


def _iso_updates(
    vmx: dict[str, str], current: VMSettings, wanted: VMSettings
) -> dict[str, str | None]:
    if wanted.iso_path == current.iso_path:
        return {}
    cd = cd_device(vmx)
    if cd is None:
        raise SettingsError(
            "Deze VM heeft geen cd-station. Voeg er een toe in VMware (VM Settings → Add)."
        )
    if wanted.iso_path is None:
        return {f"{cd}.startConnected": "FALSE"}  # ISO eruit; het pad mag blijven staan
    return {
        f"{cd}.deviceType": "cdrom-image",
        f"{cd}.fileName": wanted.iso_path,
        f"{cd}.startConnected": "TRUE",
    }


# ---------- terwijl de VM draait: alleen het netwerk wisselen (via vmrest) ----------
#
# vmrest kan het netwerk van een draaiende VM wisselen (PUT /vms/{id}/nic/{n}); VMware past
# dan zelf de .vmx aan en verbindt de adapter opnieuw. Gemeten op WS 17: dat lukt voor
# bridged, NAT en VMnets met een host-adapter (wat GET /vmnet teruggeeft). Interne VMnets
# zonder host-adapter en LAN segments kent vmrest niet: daarvoor moet de VM uit.

_LIVE_ONLY = (
    "Terwijl de VM draait, kan alleen het netwerk van een bestaande adapter wisselen. "
    "Zet de VM uit voor andere wijzigingen."
)


def vmrest_nic_target(network_id: str, nat_device: str) -> tuple[str, str]:
    """(type, vmnet) voor de body van vmrest. vmnet alleen bij custom (anders weigert hij)."""
    if network_id == "vmnet0":
        return "bridged", ""
    if network_id == nat_device:
        return "nat", ""
    if network_id == "vmnet1":
        return "hostonly", ""
    return "custom", network_id


def live_nic_changes(
    vmx: dict[str, str],
    wanted: VMSettings,
    *,
    live_networks: set[str],
    nat_device: str = "vmnet8",
) -> list[tuple[str, str]]:
    """Welke adapters (MAC) naar welk netwerk moeten. Alles behalve het netwerk moet gelijk
    blijven; anders SettingsError."""
    current = settings_from_vmx(vmx, nat_device)
    same_hw = (
        wanted.cpus == current.cpus
        and wanted.memory_mb == current.memory_mb
        and wanted.iso_path == current.iso_path
    )
    old = {a.index: a for a in current.adapters}
    new = {a.index: a for a in wanted.adapters}
    if not same_hw or old.keys() != new.keys():
        raise SettingsError(_LIVE_ONLY)
    macs = {a.index: a.mac for a in adapters_from_vmx(vmx)}
    changes: list[tuple[str, str]] = []
    for index, a in new.items():
        if a.connected_at_power_on != old[index].connected_at_power_on:
            raise SettingsError(_LIVE_ONLY)
        if a.network_id == old[index].network_id:
            continue
        if a.network_id not in live_networks:
            raise SettingsError(
                f"Naar {a.network_id} wisselen kan alleen als de VM uit staat "
                "(VMware kan dat netwerk niet wisselen terwijl de VM draait)."
            )
        mac = macs.get(index)  # type: ignore[arg-type]
        if not mac:
            raise SettingsError(
                f"Adapter {index + 1} heeft nog geen MAC-adres; zet de VM uit om te wisselen"
            )
        changes.append((mac, a.network_id))
    return changes
