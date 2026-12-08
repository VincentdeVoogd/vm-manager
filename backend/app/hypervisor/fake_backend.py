"""In-memory nep-backend: voor tests en frontend-werk zonder VMware (``HYPERVISOR=fake``)."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime

from app.hypervisor.base import (
    ActionNotAllowed,
    ConsoleTarget,
    HypervisorBackend,
    SnapshotNotFound,
    VMNotFound,
)
from app.models import (
    Adapter,
    AdapterSetting,
    CloneType,
    ConsoleInfo,
    HostAdapter,
    HostInfo,
    HostMemory,
    IpInfo,
    IpSource,
    Network,
    NetworkType,
    PowerAction,
    PowerState,
    Snapshot,
    SnapshotList,
    VMDetail,
    VMSettings,
    VMSummary,
)
from app.services.network_map import NetworkDef, build_networks
from app.services.power import check_transition, state_after

# Netwerken waar een draaiende nep-VM naartoe kan wisselen (zoals vmrest: met host-adapter).
_FAKE_LIVE = {"vmnet0", "vmnet1", "vmnet8"}

_NETWORKS = [
    NetworkDef("vmnet0", "Bridged (VMnet0)", NetworkType.BRIDGED),
    NetworkDef(
        "vmnet1",
        "Host-only (VMnet1)",
        NetworkType.HOST_ONLY,
        "192.168.56.0",
        "255.255.255.0",
        None,
        True,
    ),
    NetworkDef(
        "vmnet8",
        "NAT (VMnet8)",
        NetworkType.NAT,
        "192.168.92.0",
        "255.255.255.0",
        "192.168.92.2",
        True,
    ),
    NetworkDef("vmnet2", "VMnet2", NetworkType.CUSTOM),
]


def _adapter(index: int, net: str, mac: str, ip: str | None, source: IpSource) -> Adapter:
    if net.startswith("lan:"):
        name, net_type = "DMZ", NetworkType.LAN_SEGMENT
    else:
        d = next(n for n in _NETWORKS if n.id == net)
        name, net_type = d.name, d.type
    return Adapter(
        index=index,
        network_id=net,
        network_name=name,
        network_type=net_type,
        mac=mac,
        connected_at_power_on=True,
        device="e1000",
        ip=IpInfo(address=ip, source=source),
    )


def _default_vms() -> list[VMDetail]:
    T, L, U = IpSource.TOOLS, IpSource.DHCP_LEASE, IpSource.UNKNOWN
    return [
        VMDetail(
            id="FAKEPFSENSE01",
            name="pfSense",
            power_state=PowerState.ON,
            guest_os="freeBSD12-64",
            cpus=1,
            memory_mb=4096,
            tools_running=False,
            path=r"C:\VMs\pfSense\pfSense.vmx",
            adapters=[
                _adapter(0, "vmnet8", "00:0c:29:bf:4e:8c", "192.168.92.137", L),
                _adapter(1, "vmnet2", "00:0c:29:bf:4e:96", None, U),
                _adapter(2, "lan:52-fake", "00:0c:29:bf:4e:a0", None, U),
            ],
        ),
        VMDetail(
            id="FAKEKALI00001",
            name="Kali - Attacker",
            power_state=PowerState.ON,
            guest_os="otherlinux-64",
            cpus=4,
            memory_mb=2048,
            tools_running=True,
            path=r"C:\VMs\Kali - Attacker\Kali - Attacker.vmx",
            console=ConsoleInfo(enabled=True, port=5901, local_only=True, password_known=True),
            adapters=[_adapter(0, "vmnet2", "00:0c:29:65:0c:e0", "10.0.2.10", T)],
        ),
        VMDetail(
            id="FAKEWIN110001",
            name="Windows 11 x64",
            power_state=PowerState.OFF,
            guest_os="windows11-64",
            cpus=2,
            memory_mb=8192,
            tools_running=None,
            path=r"C:\VMs\Windows 11 x64\Windows 11 x64.vmx",
            adapters=[_adapter(0, "vmnet0", "00:0c:29:11:22:33", None, U)],
        ),
        VMDetail(
            id="FAKEWAZUH0001",
            name="WazuhUbuntu",
            power_state=PowerState.SUSPENDED,
            guest_os="ubuntu-64",
            cpus=2,
            memory_mb=4096,
            tools_running=None,
            path=r"C:\VMs\WazuhUbuntu\WazuhUbuntu.vmx",
            # VNC aan zonder RemoteDisplay.vnc.ip: luistert op het hele netwerk.
            console=ConsoleInfo(enabled=True, port=5902, local_only=False, password_known=True),
            adapters=[
                _adapter(0, "vmnet1", "00:0c:29:aa:bb:01", "192.168.56.130", L),
                _adapter(1, "lan:52-fake", "00:0c:29:aa:bb:02", None, U),
            ],
        ),
    ]


class FakeBackend(HypervisorBackend):
    name = "fake"

    def __init__(
        self,
        vms: list[VMDetail] | None = None,
        console_targets: dict[str, ConsoleTarget] | None = None,
    ) -> None:
        self._vms = {vm.id: vm for vm in (vms if vms is not None else _default_vms())}
        # Echte VNC-servers (bv. in tests) per VM-id; standaard heeft de nep-backend er geen.
        self._console_targets = console_targets or {}
        self._isos: dict[str, str] = {}
        # Snapshots per VM: (lijst in aanmaakvolgorde, huidige id)
        self._snapshots: dict[str, tuple[list[Snapshot], str | None]] = {
            vm_id: ([], None) for vm_id in self._vms
        }
        self._next_snapshot_id = 1
        self._next_clone_id = 1
        if "FAKEKALI00001" in self._vms:
            self._add_snapshot("FAKEKALI00001", "Schone installatie", datetime(2026, 11, 2, 9, 30))
            self._add_snapshot("FAKEKALI00001", "Tools + updates", datetime(2026, 11, 20, 14, 5))

    def _vm(self, vm_id: str) -> VMDetail:
        if vm_id not in self._vms:
            raise VMNotFound(vm_id)
        return self._vms[vm_id]

    async def list_vms(self) -> list[VMSummary]:
        return sorted(
            (VMSummary.model_validate(vm.model_dump()) for vm in self._vms.values()),
            key=lambda v: v.name.lower(),
        )

    def _linked_clones(self, vm: VMDetail) -> list[str]:
        return sorted(v.name for v in self._vms.values() if v.linked_clone_of == vm.name)

    async def get_vm(self, vm_id: str) -> VMDetail:
        vm = deepcopy(self._vm(vm_id))
        vm.linked_clones = self._linked_clones(vm)
        return vm

    async def power(self, vm_id: str, action: PowerAction, *, gui: bool = False) -> VMSummary:
        vm = self._vms.get(vm_id)
        if vm is None:
            raise VMNotFound(vm_id)
        check_transition(vm.power_state, action)
        vm.power_state = state_after(action)
        if vm.power_state != PowerState.ON:
            vm.tools_running = None
        return VMSummary.model_validate(vm.model_dump())

    async def enable_console(self, vm_id: str) -> ConsoleInfo:
        vm = self._vm(vm_id)
        if vm.power_state != PowerState.OFF:
            raise ActionNotAllowed("De .vmx mag alleen gewijzigd worden als de VM uit staat")
        used = {v.console.port for v in self._vms.values() if v.id != vm_id and v.console.enabled}
        port = vm.console.port or next(p for p in range(5901, 6000) if p not in used)
        vm.console = ConsoleInfo(enabled=True, port=port, local_only=True, password_known=True)
        return vm.console.model_copy()

    async def disable_console(self, vm_id: str) -> ConsoleInfo:
        vm = self._vm(vm_id)
        if vm.power_state != PowerState.OFF:
            raise ActionNotAllowed("De .vmx mag alleen gewijzigd worden als de VM uit staat")
        vm.console = vm.console.model_copy(update={"enabled": False})
        return vm.console.model_copy()

    async def console_target(self, vm_id: str) -> ConsoleTarget:
        vm = self._vm(vm_id)
        if not vm.console.enabled:
            raise ActionNotAllowed("VNC staat niet aan voor deze VM")
        if vm.power_state not in (PowerState.ON, PowerState.PAUSED):
            raise ActionNotAllowed("Start de VM eerst; de console werkt alleen als hij draait")
        if vm_id not in self._console_targets:
            raise ActionNotAllowed("De nep-backend heeft geen echte VNC-server")
        return self._console_targets[vm_id]

    # ---------- snapshots (in geheugen) ----------

    def _add_snapshot(self, vm_id: str, name: str, created: datetime | None = None) -> None:
        snaps, current = self._snapshots[vm_id]
        snap_id = str(self._next_snapshot_id)
        self._next_snapshot_id += 1
        created = (created or datetime.now()).astimezone(UTC)
        snaps.append(
            Snapshot(id=snap_id, name=name, created=created, parent_id=current, is_current=False)
        )
        self._snapshots[vm_id] = (snaps, snap_id)

    def _snapshot_list(self, vm_id: str) -> SnapshotList:
        self._vm(vm_id)
        snaps, current = self._snapshots[vm_id]
        return SnapshotList(
            current_id=current,
            snapshots=[s.model_copy(update={"is_current": s.id == current}) for s in snaps],
        )

    def _find_snapshot(self, vm_id: str, snapshot_id: str) -> Snapshot:
        snaps, _ = self._snapshots[vm_id]
        for s in snaps:
            if s.id == snapshot_id:
                return s
        raise SnapshotNotFound(snapshot_id)

    async def list_snapshots(self, vm_id: str) -> SnapshotList:
        return self._snapshot_list(vm_id)

    async def create_snapshot(self, vm_id: str, name: str) -> SnapshotList:
        self._vm(vm_id)
        if any(s.name == name for s in self._snapshots[vm_id][0]):
            raise ActionNotAllowed(f"Er bestaat al een snapshot met de naam '{name}'")
        self._add_snapshot(vm_id, name)
        return self._snapshot_list(vm_id)

    async def revert_snapshot(self, vm_id: str, snapshot_id: str) -> SnapshotList:
        self._vm(vm_id)
        self._find_snapshot(vm_id, snapshot_id)
        snaps, _ = self._snapshots[vm_id]
        self._snapshots[vm_id] = (snaps, snapshot_id)
        return self._snapshot_list(vm_id)

    async def delete_snapshot(
        self, vm_id: str, snapshot_id: str, *, with_children: bool = False
    ) -> SnapshotList:
        self._vm(vm_id)
        target = self._find_snapshot(vm_id, snapshot_id)
        snaps, current = self._snapshots[vm_id]
        doomed = {snapshot_id}
        if with_children:
            changed = True
            while changed:
                new = {s.id for s in snaps if s.parent_id in doomed} - doomed
                doomed |= new
                changed = bool(new)
        if clones := sorted({c for s in snaps if s.id in doomed for c in s.used_by_clones}):
            raise ActionNotAllowed(
                f"Deze snapshot is nodig voor gekoppelde klonen ({', '.join(clones)})"
            )
        kept = [
            s.model_copy(update={"parent_id": target.parent_id})
            if s.parent_id == snapshot_id
            else s
            for s in snaps
            if s.id not in doomed
        ]
        if current in doomed:
            current = target.parent_id
        self._snapshots[vm_id] = (kept, current)
        return self._snapshot_list(vm_id)

    # ---------- klonen en templates ----------

    async def clone_vm(
        self, vm_id: str, name: str, clone_type: CloneType, snapshot_id: str | None
    ) -> VMDetail:
        source = self._vm(vm_id)
        snapshot = self._find_snapshot(vm_id, snapshot_id) if snapshot_id else None
        if clone_type == CloneType.LINKED and snapshot is None:
            raise ActionNotAllowed("Een gekoppelde kloon heeft een snapshot nodig")
        if snapshot is None and source.power_state != PowerState.OFF:
            raise ActionNotAllowed("Zet de VM eerst uit, of kies een snapshot om van te klonen")
        if any(v.name.lower() == name.lower() for v in self._vms.values()):
            raise ActionNotAllowed(f"Er bestaat al een VM met de naam '{name}'")

        new_id = f"FAKECLONE{self._next_clone_id:04d}"
        self._next_clone_id += 1
        used = {v.console.port for v in self._vms.values() if v.console.enabled}
        console = source.console.model_copy()
        if console.enabled:
            port = next(p for p in range(5901, 6000) if p not in used)
            console = ConsoleInfo(enabled=True, port=port, local_only=True, password_known=True)
        clone = source.model_copy(
            deep=True,
            update={
                "id": new_id,
                "name": name,
                "power_state": PowerState.OFF,
                "tools_running": None,
                "path": rf"C:\VMs\{name}\{name}.vmx",
                "console": console,
                "is_template": False,
                "linked_clone_of": source.name if clone_type == CloneType.LINKED else None,
            },
        )
        for a in clone.adapters:
            a.ip = IpInfo()
        self._vms[new_id] = clone
        self._snapshots[new_id] = ([], None)
        if clone_type == CloneType.LINKED and snapshot is not None:
            snaps, current = self._snapshots[vm_id]
            self._snapshots[vm_id] = (
                [
                    s.model_copy(update={"used_by_clones": [*s.used_by_clones, name]})
                    if s.id == snapshot.id
                    else s
                    for s in snaps
                ],
                current,
            )
        return deepcopy(clone)

    async def set_template(self, vm_id: str, template: bool) -> VMDetail:
        vm = self._vm(vm_id)
        if vm.power_state != PowerState.OFF:
            raise ActionNotAllowed("De .vmx mag alleen gewijzigd worden als de VM uit staat")
        vm.is_template = template
        return deepcopy(vm)

    async def get_settings(self, vm_id: str) -> VMSettings:
        vm = self._vm(vm_id)
        return VMSettings(
            cpus=vm.cpus or 1,
            memory_mb=vm.memory_mb or 4,
            adapters=[
                AdapterSetting(
                    index=a.index,
                    network_id=a.network_id,
                    connected_at_power_on=a.connected_at_power_on,
                )
                for a in vm.adapters
            ],
            iso_path=self._isos.get(vm_id),
            cd_available=True,
            live_networks=sorted(_FAKE_LIVE) if vm.power_state == PowerState.ON else None,
        )

    def _update_live(self, vm: VMDetail, settings: VMSettings) -> VMDetail:
        """Zoals de echte backend: terwijl de VM draait alleen netwerken wisselen."""
        old = {a.index: a for a in vm.adapters}
        new = {a.index: a for a in settings.adapters}
        if (
            (settings.cpus, settings.memory_mb) != (vm.cpus, vm.memory_mb)
            or settings.iso_path != self._isos.get(vm.id)
            or old.keys() != new.keys()
            or any(new[i].connected_at_power_on != old[i].connected_at_power_on for i in old)
        ):
            raise ActionNotAllowed(
                "Terwijl de VM draait, kan alleen het netwerk van een bestaande adapter wisselen"
            )
        for i, a in new.items():
            if a.network_id != old[i].network_id and a.network_id not in _FAKE_LIVE:
                raise ActionNotAllowed(
                    f"Naar {a.network_id} wisselen kan alleen als de VM uit staat"
                )
        vm.adapters = [
            _adapter(i, new[i].network_id, a.mac or "", None, IpSource.UNKNOWN).model_copy(
                update={"connected_at_power_on": a.connected_at_power_on, "mac": a.mac}
            )
            if new[i].network_id != a.network_id
            else a
            for i, a in old.items()
        ]
        return deepcopy(vm)

    async def update_settings(self, vm_id: str, settings: VMSettings) -> VMDetail:
        vm = self._vm(vm_id)
        if vm.power_state == PowerState.ON:
            return self._update_live(vm, settings)
        if vm.power_state != PowerState.OFF:
            raise ActionNotAllowed("De .vmx mag alleen gewijzigd worden als de VM uit staat")
        known = {n.id for n in await self.list_networks()}
        old = {a.index: a for a in vm.adapters}
        adapters: list[Adapter] = []
        free = (n for n in range(10) if n not in old)
        for a in settings.adapters:
            if a.network_id not in known:
                raise ActionNotAllowed(f"Onbekend netwerk: {a.network_id}")
            if a.index is not None and a.index not in old:
                raise ActionNotAllowed(f"Adapter {a.index + 1} bestaat niet (meer)")
            index = a.index if a.index is not None else next(free)
            new = _adapter(
                index, a.network_id, old[index].mac if index in old else "", None, IpSource.UNKNOWN
            )
            adapters.append(
                new.model_copy(
                    update={
                        "connected_at_power_on": a.connected_at_power_on,
                        "mac": new.mac or None,
                    }
                )
            )
        vm.cpus, vm.memory_mb = settings.cpus, settings.memory_mb
        vm.adapters = sorted(adapters, key=lambda a: a.index)
        if settings.iso_path:
            self._isos[vm_id] = settings.iso_path
        else:
            self._isos.pop(vm_id, None)
        return deepcopy(vm)

    async def mount_tools(self, vm_id: str) -> None:
        if self._vm(vm_id).power_state != PowerState.ON:
            raise ActionNotAllowed("Start de VM eerst: de Tools-cd kan alleen in een draaiende VM")

    async def delete_vm(self, vm_id: str) -> None:
        vm = self._vm(vm_id)
        if vm.encrypted:
            raise ActionNotAllowed("Versleutelde VM: verwijder hem in VMware Workstation zelf")
        if vm.is_template:
            raise ActionNotAllowed("Template-modus staat aan: zet die eerst uit")
        if vm.power_state != PowerState.OFF:
            raise ActionNotAllowed("Zet de VM eerst uit (ook niet bij suspend of pauze)")
        if clones := self._linked_clones(vm):
            raise ActionNotAllowed(
                f"Gekoppelde klonen hebben deze VM nodig ({', '.join(clones)}). "
                "Verwijder eerst die klonen."
            )
        del self._vms[vm_id]
        del self._snapshots[vm_id]
        # Snapshots van het origineel zijn niet langer "in gebruik" door deze kloon.
        for other, (snaps, current) in self._snapshots.items():
            self._snapshots[other] = (
                [
                    s.model_copy(
                        update={"used_by_clones": [c for c in s.used_by_clones if c != vm.name]}
                    )
                    for s in snaps
                ],
                current,
            )

    async def list_networks(self) -> list[Network]:
        return build_networks(_NETWORKS, list(self._vms.values()))

    async def get_host_info(self) -> HostInfo:
        return HostInfo(
            hostname="FAKE-HOST",
            os="Windows 11",
            hypervisor=self.name,
            hypervisor_reachable=True,
            memory=HostMemory(total_mb=32768, available_mb=20480),
            adapters=[
                HostAdapter(
                    name="Wi-Fi",
                    ipv4=["192.168.1.20"],
                    mac="aa:bb:cc:dd:ee:ff",
                    is_up=True,
                    is_virtual=False,
                ),
                HostAdapter(
                    name="VMware Network Adapter VMnet8",
                    ipv4=["192.168.92.1"],
                    mac="00:50:56:c0:00:08",
                    is_up=True,
                    is_virtual=True,
                ),
            ],
        )
