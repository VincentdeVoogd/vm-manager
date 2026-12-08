"""VMwareBackend: combineert vmrest, .vmx-bestanden en de VMware-netwerkconfig."""

from __future__ import annotations

import asyncio
import glob
import ipaddress
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from app.hypervisor.base import (
    ActionFailed,
    ActionNotAllowed,
    ConsoleTarget,
    HypervisorBackend,
    HypervisorError,
    HypervisorUnavailable,
    SnapshotNotFound,
    VMNotFound,
)
from app.hypervisor.vmware.keymap import KEYMAP_NAME, KeymapError
from app.hypervisor.vmware.netconfig import NatConfig, VMwareNetConfig
from app.hypervisor.vmware.process import VmrestLauncher
from app.hypervisor.vmware.settings import (
    SettingsError,
    live_nic_changes,
    settings_from_vmx,
    settings_updates,
    vmrest_nic_target,
)
from app.hypervisor.vmware.snapshots import VmsdInfo, read_vmsd, without_missing_clones
from app.hypervisor.vmware.vmrest import AuthCheck, VmrestClient, VmrestVM, VmrestVmnet
from app.hypervisor.vmware.vmrun import Vmrun, VmrunError, normalize_path
from app.hypervisor.vmware.vmx import (
    VmxAdapter,
    VmxWriteError,
    adapters_from_vmx,
    guest_info,
    is_encrypted,
    is_template,
    read_vmx,
    vnc_config,
    write_vmx_keys,
)
from app.models import (
    Adapter,
    CloneType,
    ConsoleInfo,
    HostInfo,
    Network,
    NetworkType,
    PendingSnapshot,
    PowerAction,
    PowerState,
    SetupStatus,
    Snapshot,
    SnapshotList,
    VMDetail,
    VMSettings,
    VMSummary,
)
from app.services.console import generate_vnc_password, pick_vnc_port
from app.services.host import host_adapters, host_basics, host_memory
from app.services.ip_resolver import IpResolver, SeenIp, normalize_mac
from app.services.ip_sniffer import IpSnifferClient
from app.services.network_map import NetworkDef, build_networks
from app.services.power import check_transition

log = logging.getLogger(__name__)

_POWER_MAP = {
    "poweredon": PowerState.ON,
    "poweredoff": PowerState.OFF,
    "suspended": PowerState.SUSPENDED,
    "paused": PowerState.PAUSED,
}
_VMREST_TYPE_MAP = {
    "nat": NetworkType.NAT,
    "hostonly": NetworkType.HOST_ONLY,
    "bridged": NetworkType.BRIDGED,
}


_VMREST_OPS = {
    PowerAction.START: "on",
    PowerAction.SHUTDOWN: "shutdown",
    PowerAction.POWER_OFF: "off",
    PowerAction.SUSPEND: "suspend",
    PowerAction.PAUSE: "pause",
    PowerAction.RESUME: "unpause",
}


class _RunningVMs:
    """``vmrun list`` hoogstens één keer per request, en alleen als het nodig is."""

    def __init__(self, vmrun: Vmrun | None) -> None:
        self._vmrun = vmrun
        self._task: asyncio.Task[set[str] | None] | None = None

    async def _load(self) -> set[str] | None:
        if self._vmrun is None:
            return None
        try:
            return await self._vmrun.list_running()
        except HypervisorError as exc:
            log.warning("vmrun list faalde: %s", exc)
            return None

    async def get(self) -> set[str] | None:
        if self._task is None:
            self._task = asyncio.ensure_future(self._load())
        return await self._task


def _vmnet_label(vmnet_id: str) -> str:
    return "VMnet" + vmnet_id.removeprefix("vmnet")


@dataclass
class _NetContext:
    """Alles wat nodig is om adapters aan netwerken te koppelen, één keer per request."""

    defs: dict[str, NetworkDef]
    nat: NatConfig | None
    lan_names: dict[str, str]
    resolver: IpResolver
    vmnet_types: dict[str, NetworkType] = field(default_factory=dict)

    def subnet_of(self, network_id: str) -> ipaddress.IPv4Network | None:
        d = self.defs.get(network_id)
        if not d or not d.subnet or not d.netmask:
            return None
        try:
            return ipaddress.IPv4Network(f"{d.subnet}/{d.netmask}", strict=False)
        except ValueError:
            return None

    def network_for(self, a: VmxAdapter) -> tuple[str, str, NetworkType]:
        """(network_id, naam, type) voor een adapter uit de .vmx."""
        match a.connection_type:
            case "bridged":
                vmnet = "vmnet0"
            case "nat":
                vmnet = self.nat.device if self.nat else "vmnet8"
            case "hostonly":
                vmnet = "vmnet1"
            case "pvn":
                pvn = a.pvn_id or "?"
                return f"lan:{pvn}", self.lan_names.get(pvn, "LAN segment"), NetworkType.LAN_SEGMENT
            case _:  # "custom" en onbekende types
                vmnet = a.vnet or "vmnet0"
        if d := self.defs.get(vmnet):
            return d.id, d.name, d.type
        return vmnet, _vmnet_label(vmnet), NetworkType.CUSTOM


class VMwareBackend(HypervisorBackend):
    name = "vmware"

    def __init__(
        self,
        vmrest: VmrestClient,
        netconfig: VMwareNetConfig,
        vmrun: Vmrun | None = None,
        vmnet_cache_seconds: float = 30.0,
        vmnet_max_stale_seconds: float = 600.0,
        sniffer: IpSnifferClient | None = None,
        launcher: VmrestLauncher | None = None,
        save_credentials: Callable[[str, str], None] | None = None,
        vmrest_cfg: Path | None = None,
        keymap: Callable[[], Path] | None = None,
    ) -> None:
        self.vmrest = vmrest
        self.netconfig = netconfig
        self._keymap = keymap  # maakt de eigen VNC-toetsentabel en geeft het pad
        self.sniffer = sniffer  # optionele IP-sniffer-service (alleen lezen)
        # Instelscherm: vmrest zelf starten, gegevens bewaren (Credential Manager), en
        # nagaan of 'vmrest -C' ooit gebeurde (dan bestaat vmrest.cfg in je profiel).
        self.launcher = launcher
        self._save_credentials = save_credentials
        self._vmrest_cfg = vmrest_cfg
        self.vmrun = vmrun
        self._action_locks: dict[str, asyncio.Lock] = {}
        # vmrest GET /vmnet duurt ~2,3 s (gemeten met vmrest 1.3.1) en verandert zelden.
        self._vmnet_cache_seconds = vmnet_cache_seconds
        self._vmnet_max_stale = vmnet_max_stale_seconds
        self._vmnet_cache: tuple[float, list[VmrestVmnet]] | None = None
        self._vmnet_lock = asyncio.Lock()
        self._vmnet_refresh: asyncio.Task[None] | None = None
        # Snapshots van draaiende VM's waarvan vmrun nog geheugen wegschrijft.
        self._pending_snapshots: dict[str, tuple[PendingSnapshot, asyncio.Task[None]]] = {}
        self._snapshot_errors: dict[str, str] = {}
        self._snapshot_poll_seconds = 0.5
        self._snapshot_appear_timeout = 120.0

    async def warmup(self) -> None:
        """Bij het opstarten: de trage netwerklijst alvast ophalen."""
        try:
            await self._fetch_vmnets()
        except HypervisorError as exc:
            log.debug("Netwerken vooraf ophalen mislukt: %s", exc)

    async def close(self) -> None:
        if self._vmnet_refresh is not None:
            self._vmnet_refresh.cancel()
        await self.vmrest.close()
        if self.launcher is not None:
            self.launcher.stop()

    # ---------- instelscherm ----------

    async def setup_status(self) -> SetupStatus:
        check = await self.vmrest.check_auth()
        if check == AuthCheck.UNREACHABLE and self.launcher is not None:
            await self.launcher.ensure()
            check = await self.vmrest.check_auth()
        configured = self._vmrest_cfg.is_file() if self._vmrest_cfg else None
        message = {
            AuthCheck.OK: None,
            AuthCheck.UNAUTHORIZED: "vmrest draait, maar gebruiker of wachtwoord ontbreekt of "
            "klopt niet. Vul de gegevens in die je bij 'vmrest -C' koos.",
            AuthCheck.UNREACHABLE: "vmrest is niet bereikbaar."
            + (" Stel het eerst eenmalig in met 'vmrest -C'." if configured is False else ""),
        }[check]
        return SetupStatus(
            ready=check == AuthCheck.OK,
            hypervisor=self.name,
            vmrest_configured=configured,
            vmrest_reachable=check != AuthCheck.UNREACHABLE,
            authenticated=check == AuthCheck.OK,
            user=self.vmrest.user,
            message=message,
        )

    async def configure_vmrest(self, user: str, password: str) -> SetupStatus:
        """Gegevens eerst testen; alleen als vmrest ze aanvaardt, gebruiken en bewaren."""
        credentials = (user, password)
        check = await self.vmrest.check_auth(credentials)
        if check == AuthCheck.UNREACHABLE and self.launcher is not None:
            await self.launcher.ensure()
            check = await self.vmrest.check_auth(credentials)
        if check == AuthCheck.UNREACHABLE:
            raise HypervisorUnavailable(
                "vmrest is niet bereikbaar. Stel het eenmalig in met 'vmrest -C' "
                "en probeer opnieuw."
            )
        if check == AuthCheck.UNAUTHORIZED:
            raise ActionFailed("vmrest weigert deze gebruiker of dit wachtwoord.")
        self.vmrest.set_credentials(credentials)
        if self._save_credentials is not None:
            await asyncio.to_thread(self._save_credentials, user, password)
        log.info("vmrest-gegevens ingesteld voor gebruiker %s", user)  # nooit het wachtwoord
        return await self.setup_status()

    # ---------- helpers ----------

    @staticmethod
    def _safe_vmx_path(vm: VmrestVM) -> Path:
        """Alleen .vmx-bestanden die vmrest zelf teruggeeft, en echt een .vmx."""
        path = Path(vm.path)
        if path.suffix.lower() != ".vmx" or not path.is_absolute():
            raise HypervisorError(f"Onverwacht VM-pad van vmrest voor {vm.id}")
        return path

    def _read_vmx(self, vm: VmrestVM) -> dict[str, str]:
        try:
            return read_vmx(self._safe_vmx_path(vm))
        except OSError as exc:
            log.warning("Kan .vmx van %s niet lezen: %s", vm.id, exc)
            return {}

    async def _power(self, vm: VmrestVM, running: _RunningVMs) -> PowerState:
        try:
            power = await self.vmrest.get_power(vm.id)
        except HypervisorUnavailable:
            raise
        except HypervisorError:
            # bv. versleutelde VM (vmrest code 110): vraag het aan vmrun.
            return await self._power_fallback(vm, running)
        return _POWER_MAP.get(power.power_state.lower(), PowerState.UNKNOWN)

    async def _power_fallback(self, vm: VmrestVM, running: _RunningVMs) -> PowerState:
        """Status zonder vmrest: draait hij volgens ``vmrun list``? Zo niet, is er een
        suspend-bestand (.vmss)? Pauze is zo niet te zien: dan tonen we 'aan'."""
        running_paths = await running.get()
        if running_paths is None:
            return PowerState.UNKNOWN
        path = self._safe_vmx_path(vm)
        if normalize_path(path) in running_paths:
            return PowerState.ON
        has_vmss = await asyncio.to_thread(lambda: any(path.parent.glob("*.vmss")))
        return PowerState.SUSPENDED if has_vmss else PowerState.OFF

    async def _tools_ips(self, vm_id: str) -> dict[str, str | None] | None:
        """MAC → eerste IPv4 volgens VMware Tools (None = Tools kent de adapter, maar die heeft
        geen IPv4, bv. alleen IPv6 link-local). None als Tools niet antwoordt."""
        try:
            nic_ips = await self.vmrest.get_nic_ips(vm_id)
        except HypervisorUnavailable:
            raise
        except (HypervisorError, ValueError):
            return None
        result: dict[str, str | None] = {}
        for nic in nic_ips.nics:
            result[normalize_mac(nic.mac)] = None
            for ip in nic.ip:
                try:
                    addr = ipaddress.ip_interface(ip).ip
                except ValueError:
                    continue
                if addr.version == 4:
                    result[normalize_mac(nic.mac)] = str(addr)
                    break
        return result

    async def _find_vm(self, vm_id: str) -> VmrestVM:
        for vm in await self.vmrest.list_vms():
            if vm.id == vm_id:
                return vm
        raise VMNotFound(vm_id)

    async def _cached_vmnets(self) -> list[VmrestVmnet]:
        """vmrest GET /vmnet duurt ~2,3 s (gemeten, WS 17; alle andere calls ~10 ms).

        "Stale-while-revalidate": na vmnet_cache_seconds krijg je meteen de vorige lijst en
        halen we op de achtergrond een nieuwe. Alleen als de lijst ontbreekt of heel oud is
        (vmnet_max_stale_seconds) wacht het request erop. De netwerkinstellingen veranderen
        zelden (Virtual Network Editor), dus dat is een goede ruil.
        """
        cache = self._vmnet_cache
        if cache is not None:
            age = time.monotonic() - cache[0]
            if age < self._vmnet_cache_seconds:
                return cache[1]
            if age < self._vmnet_max_stale:
                self._refresh_vmnets_in_background()
                return cache[1]
        return await self._fetch_vmnets()

    async def _fetch_vmnets(self) -> list[VmrestVmnet]:
        # Lock: bij gelijktijdige requests maar één trage /vmnet-call.
        async with self._vmnet_lock:
            cache = self._vmnet_cache
            if cache and time.monotonic() - cache[0] < self._vmnet_cache_seconds:
                return cache[1]  # net door een ander request opgehaald
            vmnets = await self.vmrest.list_vmnets()  # fouten niet cachen
            self._vmnet_cache = (time.monotonic(), vmnets)
            return vmnets

    def _refresh_vmnets_in_background(self) -> None:
        if self._vmnet_refresh is not None and not self._vmnet_refresh.done():
            return

        async def refresh() -> None:
            try:
                await self._fetch_vmnets()
            except HypervisorError as exc:  # vorige lijst blijft gelden
                log.debug("Netwerken vernieuwen mislukt: %s", exc)

        self._vmnet_refresh = asyncio.create_task(refresh())

    async def _net_context(self) -> _NetContext:
        nat = self.netconfig.nat()
        dhcp_subnets = self.netconfig.dhcp_subnets()
        try:
            vmnets = await self._cached_vmnets()
        except HypervisorUnavailable:
            raise
        except HypervisorError:
            vmnets = []
            log.warning("vmrest /vmnet faalde; netwerken alleen uit config-bestanden")

        defs: dict[str, NetworkDef] = {
            "vmnet0": NetworkDef(id="vmnet0", name="Bridged (VMnet0)", type=NetworkType.BRIDGED)
        }
        for v in vmnets:
            defs[v.name.lower()] = self._def_from_vmrest(v, nat)
        # Aanvullen/terugvallen op vmnetdhcp.conf en vmnetnat.conf. Een VMnet dat wel in
        # vmnetdhcp.conf staat maar niet in vmrest, heeft geen host-adapter (meer): dat is
        # vaak een overblijfsel, dus alleen tonen als er een VM aan hangt.
        for vmnet, sub in dhcp_subnets.items():
            d = defs.get(vmnet)
            if d is None:
                is_nat = nat is not None and nat.device == vmnet
                if is_nat:
                    guess = NetworkType.NAT
                elif vmnets:
                    guess = NetworkType.CUSTOM
                else:  # vmrest /vmnet faalde: beste gok
                    guess = NetworkType.HOST_ONLY
                d = defs[vmnet] = NetworkDef(
                    id=vmnet, name=_vmnet_label(vmnet), type=guess, optional=not is_nat
                )
            d.subnet = d.subnet or sub.subnet
            d.netmask = d.netmask or sub.netmask
            d.dhcp = True
        # Register (Virtual Network Editor): subnet van elk VMnet, ook zonder DHCP of
        # host-adapter. Onbekende VMnets alleen tonen als er een VM aan hangt.
        for vmnet, reg in self.netconfig.registry_vmnets().items():
            if reg.subnet is None or vmnet == "vmnet0":
                continue
            d = defs.get(vmnet)
            if d is None:
                d = defs[vmnet] = NetworkDef(
                    id=vmnet, name=_vmnet_label(vmnet), type=NetworkType.CUSTOM, optional=True
                )
            if not d.subnet:
                d.subnet = str(reg.subnet.network_address)
                d.netmask = str(reg.subnet.netmask)
        if nat and nat.device in defs:
            d = defs[nat.device]
            d.type = NetworkType.NAT
            d.gateway = nat.gateway
            d.subnet = d.subnet or nat.subnet
            d.netmask = d.netmask or nat.netmask

        mac_to_ip: dict[str, str] = {}
        dhcp_vmnets = [d.id for d in defs.values() if d.dhcp]
        results = await asyncio.gather(
            *(self.vmrest.get_mac_to_ip(v) for v in dhcp_vmnets), return_exceptions=True
        )
        for res in results:
            if isinstance(res, HypervisorUnavailable):
                raise res
            if isinstance(res, list):
                mac_to_ip.update({normalize_mac(m.mac): m.ip for m in res})

        return _NetContext(
            defs=defs,
            nat=nat,
            lan_names=self.netconfig.lan_segment_names(),
            resolver=IpResolver(
                leases=self.netconfig.leases(), mac_to_ip=mac_to_ip, seen=await self._seen_ips()
            ),
        )

    async def _seen_ips(self) -> list[SeenIp]:
        if self.sniffer is None:
            return []
        reading = await self.sniffer.read()
        return [
            SeenIp(network=s.network, mac=s.mac, ip=s.ip, last_seen=s.last_seen)
            for s in reading.sightings()
        ]

    @staticmethod
    def _def_from_vmrest(v: VmrestVmnet, nat: NatConfig | None) -> NetworkDef:
        vmnet = v.name.lower()
        net_type = _VMREST_TYPE_MAP.get(v.type.lower(), NetworkType.CUSTOM)
        if nat and nat.device == vmnet:
            net_type = NetworkType.NAT
        label = _vmnet_label(vmnet)
        name = {
            NetworkType.NAT: f"NAT ({label})",
            NetworkType.BRIDGED: f"Bridged ({label})",
            NetworkType.HOST_ONLY: f"Host-only ({label})",
        }.get(net_type, label)
        return NetworkDef(
            id=vmnet, name=name, type=net_type, subnet=v.subnet, netmask=v.mask, dhcp=v.dhcp
        )

    async def _detail(
        self, vm: VmrestVM, ctx: _NetContext, running: _RunningVMs | None = None
    ) -> VMDetail:
        vmx = await asyncio.to_thread(self._read_vmx, vm)
        clone_of, linked_clones = await asyncio.to_thread(_clone_relations, Path(vm.path))
        power = await self._power(vm, running or _RunningVMs(self.vmrun))
        tools_ips = await self._tools_ips(vm.id) if power == PowerState.ON else None
        name, guest_os, cpus, memory = guest_info(vmx)
        encrypted = is_encrypted(vmx)

        adapters = []
        # Bij een versleutelde VM zit de netwerkconfig in encryption.data: niet gokken.
        for a in [] if encrypted else adapters_from_vmx(vmx):
            net_id, net_name, net_type = ctx.network_for(a)
            adapters.append(
                Adapter(
                    index=a.index,
                    network_id=net_id,
                    network_name=net_name,
                    network_type=net_type,
                    mac=a.mac,
                    connected_at_power_on=a.start_connected,
                    device=a.device,
                    label=None if a.connection_type == "pvn" else a.label,
                    ip=ctx.resolver.resolve(a.mac, tools_ips, ctx.subnet_of(net_id), net_id),
                )
            )
        return VMDetail(
            id=vm.id,
            name=name or Path(vm.path).stem,
            power_state=power,
            guest_os=guest_os,
            cpus=cpus,
            memory_mb=memory,
            encrypted=encrypted,
            path=vm.path,
            tools_running=(tools_ips is not None) if power == PowerState.ON else None,
            adapters=adapters,
            console=_console_info(vmx),
            is_template=is_template(vmx),
            linked_clone_of=clone_of,
            linked_clones=linked_clones,
        )

    # ---------- publieke API ----------

    async def list_vms(self) -> list[VMSummary]:
        vms = await self.vmrest.list_vms()
        running = _RunningVMs(self.vmrun)
        result = await asyncio.gather(*(self._summary(vm, running) for vm in vms))
        return sorted(result, key=lambda v: v.name.lower())

    async def _summary(self, vm: VmrestVM, running: _RunningVMs) -> VMSummary:
        vmx = await asyncio.to_thread(self._read_vmx, vm)
        name, guest_os, cpus, memory = guest_info(vmx)
        return VMSummary(
            id=vm.id,
            name=name or Path(vm.path).stem,
            power_state=await self._power(vm, running),
            guest_os=guest_os,
            cpus=cpus,
            memory_mb=memory,
            encrypted=is_encrypted(vmx),
            is_template=is_template(vmx),
        )

    async def get_vm(self, vm_id: str) -> VMDetail:
        vm = await self._find_vm(vm_id)
        return await self._detail(vm, await self._net_context())

    async def list_networks(self) -> list[Network]:
        vms, ctx = await asyncio.gather(self.vmrest.list_vms(), self._net_context())
        running = _RunningVMs(self.vmrun)
        details = await asyncio.gather(*(self._detail(vm, ctx, running) for vm in vms))
        return build_networks(list(ctx.defs.values()), list(details))

    async def power(self, vm_id: str, action: PowerAction, *, gui: bool = False) -> VMSummary:
        async with self._lock_for(vm_id):
            vm = await self._find_vm(vm_id)
            vmx_path = self._safe_vmx_path(vm)
            vmx = await asyncio.to_thread(self._read_vmx, vm)
            encrypted = is_encrypted(vmx)
            state = await self._power(vm, _RunningVMs(self.vmrun))
            check_transition(state, action)
            if action == PowerAction.START and state == PowerState.OFF and not encrypted:
                await self._keymap_before_start(vmx_path, vmx)

            # vmrest kan geen GUI openen en weigert versleutelde VM's: dan vmrun.
            use_vmrun = encrypted or (gui and action == PowerAction.START)
            try:
                if use_vmrun:
                    await self._power_via_vmrun(vmx_path, action, gui=gui)
                else:
                    await self.vmrest.set_power(vm.id, _VMREST_OPS[action])
            except HypervisorUnavailable:
                raise
            except HypervisorError as exc:
                raise ActionFailed(_explain_failure(action, exc, encrypted=encrypted)) from exc
            return await self._summary(vm, _RunningVMs(self.vmrun))

    async def _keymap_before_start(self, path: Path, vmx: dict[str, str]) -> None:
        """Vlak voor het starten (de VM staat dan nog uit) de eigen toetsentabel in de .vmx
        zetten, als de console aan staat maar de tabel nog ontbreekt (bv. console aangezet
        vóór die tabel bestond). Lukt het niet, dan start de VM gewoon: zonder tabel werkt
        alleen de <>-toets niet."""
        cfg = vnc_config(vmx)
        if not cfg.enabled:
            return
        keymap = await self._ensure_keymap()
        if keymap is None or cfg.keymap_file == str(keymap):
            return
        try:
            await self._write(path, {"RemoteDisplay.vnc.keyMapFile": str(keymap)})
        except ActionFailed as exc:
            log.warning("Toetsentabel niet ingesteld vóór starten: %s", exc)

    async def _power_via_vmrun(self, vmx: Path, action: PowerAction, *, gui: bool) -> None:
        if self.vmrun is None:
            raise HypervisorError("vmrun is niet geconfigureerd")
        match action:
            case PowerAction.START:
                await self.vmrun.start(vmx, gui=gui)
            case PowerAction.SHUTDOWN:
                await self.vmrun.stop(vmx, hard=False)
            case PowerAction.POWER_OFF:
                await self.vmrun.stop(vmx, hard=True)
            case PowerAction.SUSPEND:
                await self.vmrun.suspend(vmx)
            case PowerAction.PAUSE:
                await self.vmrun.pause(vmx)
            case PowerAction.RESUME:
                await self.vmrun.unpause(vmx)

    # ---------- console (VNC) ----------

    def _lock_for(self, vm_id: str) -> asyncio.Lock:
        if pending := self._pending_snapshots.get(vm_id):
            raise ActionNotAllowed(
                f"VMware schrijft het geheugen van snapshot '{pending[0].name}' nog weg; "
                "wacht tot dat klaar is (kan enkele minuten duren)"
            )
        lock = self._action_locks.setdefault(vm_id, asyncio.Lock())
        if lock.locked():
            raise ActionNotAllowed("Er loopt al een actie op deze VM; wacht tot die klaar is")
        return lock

    async def _writable_vmx(self, vm: VmrestVM) -> tuple[Path, dict[str, str]]:
        """Pad + inhoud van de .vmx, maar alleen als we die veilig mogen wijzigen."""
        path = self._safe_vmx_path(vm)
        vmx = await asyncio.to_thread(self._read_vmx, vm)
        if not vmx:
            raise ActionFailed("De .vmx kon niet gelezen worden")
        if is_encrypted(vmx):
            raise ActionNotAllowed(
                "Versleutelde VM: de instellingen zitten versleuteld in de .vmx. "
                "Wijzig dit via VMware Workstation zelf (VM Settings → Options)."
            )
        state = await self._power(vm, _RunningVMs(self.vmrun))
        if state != PowerState.OFF:
            # Ook niet bij suspend: VMware schrijft de .vmx bij hervatten opnieuw weg.
            raise ActionNotAllowed("De .vmx mag alleen gewijzigd worden als de VM uit staat")
        return path, vmx

    async def _taken_vnc_ports(self, except_id: str) -> set[int]:
        vms = [vm for vm in await self.vmrest.list_vms() if vm.id != except_id]
        vmxs = await asyncio.gather(*(asyncio.to_thread(self._read_vmx, vm) for vm in vms))
        return {cfg.port for cfg in map(vnc_config, vmxs) if cfg.enabled and cfg.port}

    async def _write(self, path: Path, updates: dict[str, str | None]) -> None:
        try:
            backup = await asyncio.to_thread(write_vmx_keys, path, updates)
        except (OSError, VmxWriteError) as exc:
            raise ActionFailed(f"De .vmx kon niet geschreven worden: {exc}") from exc
        log.info("%s gewijzigd: %s (backup: %s)", path.name, sorted(updates), backup.name)

    async def enable_console(self, vm_id: str) -> ConsoleInfo:
        async with self._lock_for(vm_id):
            vm = await self._find_vm(vm_id)
            path, vmx = await self._writable_vmx(vm)
            current = vnc_config(vmx)

            taken = await self._taken_vnc_ports(vm_id)
            port = current.port
            if port is None or port in taken:
                port = await asyncio.to_thread(pick_vnc_port, taken)
                if port is None:
                    raise ActionFailed("Geen vrije VNC-poort tussen 5901 en 5999")

            updates: dict[str, str | None] = {
                "RemoteDisplay.vnc.enabled": "TRUE",
                "RemoteDisplay.vnc.port": str(port),
                # Zonder deze sleutel luistert VMware op 0.0.0.0 én [::] (zelf gemeten).
                "RemoteDisplay.vnc.ip": "127.0.0.1",
            }
            if not current.password:
                updates["RemoteDisplay.vnc.password"] = generate_vnc_password()
                # Een oud, versluierd wachtwoord zou het nieuwe kunnen overschaduwen.
                updates["RemoteDisplay.vnc.key"] = None
            keymap = await self._ensure_keymap()
            if keymap is not None:
                updates["RemoteDisplay.vnc.keyMapFile"] = str(keymap)
            await self._write(path, updates)
            return _console_info(await asyncio.to_thread(self._read_vmx, vm))

    async def _ensure_keymap(self) -> Path | None:
        """Toetsentabel (opnieuw) schrijven; zonder tabel werkt de console ook, op de
        <>-toets na. Daarom alleen een waarschuwing als het mislukt."""
        if self._keymap is None:
            return None
        try:
            return await asyncio.to_thread(self._keymap)
        except (KeymapError, OSError) as exc:
            log.warning("Eigen VNC-toetsentabel niet beschikbaar: %s", exc)
            return None

    async def disable_console(self, vm_id: str) -> ConsoleInfo:
        async with self._lock_for(vm_id):
            vm = await self._find_vm(vm_id)
            path, vmx = await self._writable_vmx(vm)
            if vnc_config(vmx).enabled:
                await self._write(path, {"RemoteDisplay.vnc.enabled": "FALSE"})
            return _console_info(await asyncio.to_thread(self._read_vmx, vm))

    async def console_target(self, vm_id: str) -> ConsoleTarget:
        vm = await self._find_vm(vm_id)
        vmx = await asyncio.to_thread(self._read_vmx, vm)
        cfg = vnc_config(vmx)
        if not cfg.enabled or cfg.port is None:
            raise ActionNotAllowed("VNC staat niet aan voor deze VM")
        if cfg.keymap_file:
            await self._ensure_keymap()  # bestand weg (bv. opgeruimd)? Dan opnieuw maken.
        state = await self._power(vm, _RunningVMs(self.vmrun))
        if state not in (PowerState.ON, PowerState.PAUSED):
            raise ActionNotAllowed("Start de VM eerst; de console werkt alleen als hij draait")
        # We verbinden altijd via loopback, ook als VMware (verkeerd) op 0.0.0.0 luistert.
        return ConsoleTarget(host="127.0.0.1", port=cfg.port, password=cfg.password)

    # ---------- snapshots (lezen uit .vmsd, wijzigen via vmrun) ----------

    async def _snapshot_target(self, vm_id: str) -> tuple[Path, bool]:
        """(.vmx-pad, versleuteld?) van een VM."""
        vm = await self._find_vm(vm_id)
        path = self._safe_vmx_path(vm)
        return path, is_encrypted(await asyncio.to_thread(self._read_vmx, vm))

    @staticmethod
    async def _read_snapshots(vmx: Path) -> VmsdInfo:
        try:
            return await asyncio.to_thread(lambda: without_missing_clones(read_vmsd(vmx)))
        except OSError as exc:
            raise HypervisorError(f"Snapshotbestand (.vmsd) niet leesbaar: {exc}") from exc

    def _vmrun_required(self) -> Vmrun:
        if self.vmrun is None:
            raise HypervisorError("vmrun is niet geconfigureerd (nodig voor snapshots)")
        return self.vmrun

    async def _writable_snapshots(self, vm_id: str) -> tuple[Vmrun, Path, VmsdInfo]:
        vmrun = self._vmrun_required()
        path, encrypted = await self._snapshot_target(vm_id)
        if encrypted:
            raise ActionNotAllowed(_ENCRYPTED_SNAPSHOTS)
        return vmrun, path, await self._read_snapshots(path)

    @staticmethod
    def _vmrun_path(info: VmsdInfo, snapshot_id: str) -> str:
        if info.by_uid(snapshot_id) is None:
            raise SnapshotNotFound(snapshot_id)
        path = info.vmrun_path(snapshot_id)
        if path is None:
            raise ActionNotAllowed(
                "vmrun kan deze snapshot niet eenduidig vinden (er staat een '/' in de naam "
                "van de snapshot of een ouder). Hernoem hem in VMware Workstation."
            )
        return path

    async def list_snapshots(self, vm_id: str) -> SnapshotList:
        path, encrypted = await self._snapshot_target(vm_id)
        if encrypted:
            return SnapshotList(supported=False)
        return self._with_background_state(vm_id, await self._read_snapshots(path))

    def _with_background_state(self, vm_id: str, info: VmsdInfo) -> SnapshotList:
        result = _snapshot_list(info)
        if vm_id in self._pending_snapshots:
            result.pending = self._pending_snapshots[vm_id][0]
        result.background_error = self._snapshot_errors.pop(vm_id, None)
        return result

    async def create_snapshot(self, vm_id: str, name: str) -> SnapshotList:
        """Bij een draaiende VM neemt VMware een "lazy snapshot": de snapshot staat er na
        een seconde, maar het geheugen (bv. 2 GB) wordt daarna traag weggeschreven en
        ``vmrun snapshot`` wacht daarop (gemeten: 3,5 min). Daarom wachten we alleen tot
        de snapshot in de .vmsd staat; vmrun loopt verder op de achtergrond en houdt zolang
        de lock van de VM vast."""
        lock = self._lock_for(vm_id)
        await lock.acquire()
        handed_over = False
        try:
            vmrun, path, info = await self._writable_snapshots(vm_id)
            if any(s.name == name for s in info.snapshots):
                raise ActionNotAllowed(f"Er bestaat al een snapshot met de naam '{name}'")
            known = {s.uid for s in info.snapshots}
            task = asyncio.create_task(vmrun.snapshot(path, name))
            appeared = await self._wait_for_new_snapshot(path, name, known, task)

            if task.done():
                if (exc := task.exception()) is not None:
                    if isinstance(exc, VmrunError):
                        raise ActionFailed(f"Snapshot maken mislukt: {exc}") from exc
                    raise exc
                return self._with_background_state(vm_id, await self._read_snapshots(path))

            # vmrun schrijft nog geheugen weg: lock overdragen aan de achtergrondtaak.
            pending = PendingSnapshot(name=name, started=datetime.now(UTC))
            self._pending_snapshots[vm_id] = (pending, task)
            task.add_done_callback(lambda t: self._snapshot_finished(vm_id, name, t, lock))
            handed_over = True
            return self._with_background_state(vm_id, appeared or await self._read_snapshots(path))
        finally:
            if not handed_over:
                lock.release()

    async def _wait_for_new_snapshot(
        self, vmx: Path, name: str, known: set[str], task: asyncio.Task[None]
    ) -> VmsdInfo | None:
        """Wacht tot de nieuwe snapshot in de .vmsd staat, of tot vmrun klaar is."""
        deadline = time.monotonic() + self._snapshot_appear_timeout
        while time.monotonic() < deadline:
            done, _ = await asyncio.wait({task}, timeout=self._snapshot_poll_seconds)
            if done:
                return None
            info = await self._read_snapshots(vmx)
            if any(s.uid not in known and s.name == name for s in info.snapshots):
                return info
        return None  # verschijnt niet op tijd: toch teruggeven, met "pending"

    def _snapshot_finished(
        self, vm_id: str, name: str, task: asyncio.Task[None], lock: asyncio.Lock
    ) -> None:
        self._pending_snapshots.pop(vm_id, None)
        lock.release()
        if task.cancelled():
            return
        if (exc := task.exception()) is not None:
            log.warning("Snapshot '%s' van %s mislukte op de achtergrond: %s", name, vm_id, exc)
            self._snapshot_errors[vm_id] = f"Snapshot '{name}' afronden mislukt: {exc}"
        else:
            log.info("Snapshot '%s' van %s volledig weggeschreven", name, vm_id)

    async def revert_snapshot(self, vm_id: str, snapshot_id: str) -> SnapshotList:
        async with self._lock_for(vm_id):
            vmrun, path, info = await self._writable_snapshots(vm_id)
            target = self._vmrun_path(info, snapshot_id)
            try:
                await vmrun.revert_to_snapshot(path, target)
            except VmrunError as exc:
                raise ActionFailed(f"Terugzetten mislukt: {exc}") from exc
            return _snapshot_list(await self._read_snapshots(path))

    async def delete_snapshot(
        self, vm_id: str, snapshot_id: str, *, with_children: bool = False
    ) -> SnapshotList:
        async with self._lock_for(vm_id):
            vmrun, path, info = await self._writable_snapshots(vm_id)
            target = self._vmrun_path(info, snapshot_id)
            affected = info.subtree(snapshot_id) if with_children else [info.by_uid(snapshot_id)]
            clones = [c for s in affected if s is not None for c in s.clones]
            if clones:
                names = ", ".join(sorted({_vmx_stem(c) for c in clones}))
                raise ActionNotAllowed(
                    f"Deze snapshot is nodig voor gekoppelde klonen ({names}). "
                    "Verwijder eerst die klonen, of maak er volledige klonen van in VMware."
                )
            try:
                await vmrun.delete_snapshot(path, target, with_children=with_children)
            except VmrunError as exc:
                raise ActionFailed(f"Verwijderen mislukt: {exc}") from exc
            return _snapshot_list(await self._read_snapshots(path))

    # ---------- klonen en templates ----------

    async def clone_vm(
        self, vm_id: str, name: str, clone_type: CloneType, snapshot_id: str | None
    ) -> VMDetail:
        linked = clone_type == CloneType.LINKED
        async with self._lock_for(vm_id):
            vmrun = self._vmrun_required()
            vm = await self._find_vm(vm_id)
            src = self._safe_vmx_path(vm)
            src_vmx = await asyncio.to_thread(self._read_vmx, vm)
            if is_encrypted(src_vmx):
                raise ActionNotAllowed(
                    "Versleutelde VM: vmrun vraagt dan het VM-wachtwoord. "
                    "Kloon hem in VMware Workstation zelf (VM → Manage → Clone)."
                )

            snapshot_path: str | None = None
            if snapshot_id is not None:
                snapshot_path = self._vmrun_path(await self._read_snapshots(src), snapshot_id)
            elif linked:
                raise ActionNotAllowed("Een gekoppelde kloon heeft een snapshot nodig")
            elif await self._power(vm, _RunningVMs(self.vmrun)) != PowerState.OFF:
                # Zonder snapshot kopieert vmrun de huidige schijf: die moet stilstaan.
                raise ActionNotAllowed("Zet de VM eerst uit, of kies een snapshot om van te klonen")

            target = await self._clone_target(src, name)
            try:
                await vmrun.clone(src, target, linked=linked, snapshot=snapshot_path, name=name)
            except VmrunError as exc:
                raise ActionFailed(f"Klonen mislukt: {exc}") from exc
            log.info("Kloon '%s' gemaakt van %s (%s)", name, vm_id, clone_type.value)

            await self._prepare_clone(target, vm_id)
            new_vm = await self._register(name, target)
            return await self._detail(new_vm, await self._net_context())

    async def _clone_target(self, src: Path, name: str) -> Path:
        """``<map naast het origineel>/<naam>/<naam>.vmx``. De naam is al gevalideerd
        (geen scheidingstekens, geen ..), maar we controleren het pad toch nog eens."""
        if any(v.name.lower() == name.lower() for v in await self.list_vms()):
            raise ActionNotAllowed(f"Er bestaat al een VM met de naam '{name}'")
        base = src.parent.parent
        folder = base / name
        if folder.parent != base or folder.name != name:
            raise ActionNotAllowed("Ongeldige naam voor een map")
        if await asyncio.to_thread(folder.exists):
            raise ActionNotAllowed(f"De map '{folder}' bestaat al; kies een andere naam")
        return folder / f"{name}.vmx"

    async def _prepare_clone(self, target: Path, source_id: str) -> None:
        """vmrun kopieert de .vmx, dus ook de VNC-poort en het wachtwoord van het origineel.
        Twee VM's op dezelfde poort botsen, en een gedeeld wachtwoord is geen goed idee."""
        vmx = await asyncio.to_thread(read_vmx, target)
        updates: dict[str, str | None] = {}
        if "templatevm" in vmx:
            updates["templateVM"] = None  # een kloon van een template is zelf geen template
        if vnc_config(vmx).enabled:
            taken = await self._taken_vnc_ports(except_id="")
            port = await asyncio.to_thread(pick_vnc_port, taken)
            if port is None:
                updates["RemoteDisplay.vnc.enabled"] = "FALSE"
            else:
                updates |= {
                    "RemoteDisplay.vnc.port": str(port),
                    "RemoteDisplay.vnc.ip": "127.0.0.1",
                    "RemoteDisplay.vnc.password": generate_vnc_password(),
                    "RemoteDisplay.vnc.key": None,
                }
        if updates:
            await self._write(target, updates)

    async def _register(self, name: str, target: Path) -> VmrestVM:
        """Kloon in de bibliotheek van Workstation zetten (vmrun doet dat meestal al)."""
        try:
            await self.vmrest.register_vm(name, str(target))
        except HypervisorUnavailable:
            raise
        except HypervisorError as exc:
            raise ActionFailed(
                f"Kloon gemaakt in {target.parent}, maar registreren mislukte: {exc}. "
                "Open hem via File → Open in VMware Workstation."
            ) from exc
        wanted = normalize_path(target)
        for vm in await self.vmrest.list_vms():
            if normalize_path(vm.path) == wanted:
                return vm
        raise ActionFailed(f"Kloon gemaakt in {target.parent}, maar vmrest toont hem niet")

    async def set_template(self, vm_id: str, template: bool) -> VMDetail:
        async with self._lock_for(vm_id):
            vm = await self._find_vm(vm_id)
            path, vmx = await self._writable_vmx(vm)
            if is_template(vmx) != template:
                await self._write(path, {"templateVM": "TRUE" if template else None})
            return await self._detail(vm, await self._net_context())

    # ---------- verwijderen ----------

    async def delete_vm(self, vm_id: str) -> None:
        async with self._lock_for(vm_id):
            vm = await self._find_vm(vm_id)
            path = self._safe_vmx_path(vm)
            vmx = await asyncio.to_thread(self._read_vmx, vm)
            if is_encrypted(vmx):
                raise ActionNotAllowed(_DELETE_ENCRYPTED)
            if is_template(vmx):
                raise ActionNotAllowed(_DELETE_TEMPLATE)
            if await self._power(vm, _RunningVMs(self.vmrun)) != PowerState.OFF:
                raise ActionNotAllowed(_DELETE_NOT_OFF)
            _, clones = await asyncio.to_thread(_clone_relations, path)
            if clones:
                raise ActionNotAllowed(_delete_has_clones(clones))
            try:
                await self.vmrest.delete_vm(vm_id)
            except HypervisorUnavailable:
                raise
            except HypervisorError as exc:
                raise ActionFailed(f"Verwijderen mislukt: {exc}") from exc
            log.info("VM %s verwijderd (%s)", vm_id, path.parent)
            await asyncio.to_thread(_remove_leftovers, path)
        self._action_locks.pop(vm_id, None)

    # ---------- instellingen (CPU, geheugen, netwerk, ISO) ----------

    def _nat_device(self) -> str:
        nat = self.netconfig.nat()
        return nat.device if nat else "vmnet8"

    async def get_settings(self, vm_id: str) -> VMSettings:
        vm = await self._find_vm(vm_id)
        vmx = await asyncio.to_thread(self._read_vmx, vm)
        if is_encrypted(vmx):
            raise ActionNotAllowed(
                "Versleutelde VM: de instellingen zitten versleuteld in de .vmx. "
                "Wijzig ze via VMware Workstation zelf."
            )
        settings = settings_from_vmx(vmx, await asyncio.to_thread(self._nat_device))
        if await self._power(vm, _RunningVMs(self.vmrun)) == PowerState.ON:
            settings.live_networks = sorted(await self._live_networks())
        return settings

    async def _live_networks(self) -> set[str]:
        """Netwerken waar vmrest een draaiende VM naartoe kan wisselen: bridged + de VMnets
        die vmrest kent (NAT en VMnets met een host-adapter)."""
        return {"vmnet0"} | {v.name.lower() for v in await self.vmrest.list_vmnets()}

    async def update_settings(self, vm_id: str, settings: VMSettings) -> VMDetail:
        if settings.iso_path is not None:
            await asyncio.to_thread(_check_iso, settings.iso_path)
        known = {n.id for n in await self.list_networks()}
        async with self._lock_for(vm_id):
            vm = await self._find_vm(vm_id)
            if await self._power(vm, _RunningVMs(self.vmrun)) == PowerState.ON:
                await self._update_live(vm, settings)
                return await self.get_vm(vm_id)
            path, vmx = await self._writable_vmx(vm)  # VM uit, niet versleuteld
            nat_device = await asyncio.to_thread(self._nat_device)
            try:
                updates = settings_updates(
                    vmx, settings, known_networks=known, nat_device=nat_device
                )
            except SettingsError as exc:
                raise ActionNotAllowed(str(exc)) from exc
            if updates:
                await self._write(path, updates)
        return await self.get_vm(vm_id)

    async def _update_live(self, vm: VmrestVM, settings: VMSettings) -> None:
        """VM draait: alleen netwerken wisselen, via vmrest (VMware schrijft zelf de .vmx)."""
        vmx = await asyncio.to_thread(self._read_vmx, vm)
        if not vmx or is_encrypted(vmx):
            raise ActionNotAllowed("De instellingen van deze VM zijn niet leesbaar")
        nat_device = await asyncio.to_thread(self._nat_device)
        try:
            changes = live_nic_changes(
                vmx, settings, live_networks=await self._live_networks(), nat_device=nat_device
            )
        except SettingsError as exc:
            raise ActionNotAllowed(str(exc)) from exc
        if not changes:
            return
        by_mac = {
            (n.mac_address or "").lower(): n.index for n in await self.vmrest.list_nics(vm.id)
        }
        for mac, network_id in changes:
            index = by_mac.get(mac)
            if index is None:
                raise ActionFailed(f"vmrest kent de adapter met MAC {mac} niet")
            kind, vmnet = vmrest_nic_target(network_id, nat_device)
            try:
                await self.vmrest.update_nic(vm.id, index, kind, vmnet)
            except HypervisorUnavailable:
                raise
            except HypervisorError as exc:
                raise ActionFailed(f"VMware kon het netwerk niet wisselen: {exc}") from exc

    async def mount_tools(self, vm_id: str) -> None:
        async with self._lock_for(vm_id):
            vm = await self._find_vm(vm_id)
            vmrun = self._vmrun_required()
            state = await self._power(vm, _RunningVMs(self.vmrun))
            if state != PowerState.ON:
                raise ActionNotAllowed(
                    "Start de VM eerst: de Tools-cd kan alleen in een draaiende VM"
                )
            try:
                await vmrun.install_tools(self._safe_vmx_path(vm))
            except HypervisorUnavailable:
                raise
            except HypervisorError as exc:
                raise ActionFailed(f"VMware kon de Tools-cd niet koppelen: {exc}") from exc

    async def get_host_info(self) -> HostInfo:
        hostname, os_name = host_basics()
        reachable, adapters = await asyncio.gather(
            self.vmrest.ping(), asyncio.to_thread(host_adapters)
        )
        return HostInfo(
            hostname=hostname,
            os=os_name,
            hypervisor=self.name,
            hypervisor_reachable=reachable,
            adapters=adapters,
            ip_sniffer=(await self.sniffer.read()).info() if self.sniffer else None,
            memory=host_memory(),
        )


_ENCRYPTED_SNAPSHOTS = (
    "Versleutelde VM: vmrun vraagt dan het VM-wachtwoord. "
    "Beheer snapshots in VMware Workstation zelf (VM → Snapshot)."
)


def _snapshot_list(info: VmsdInfo) -> SnapshotList:
    return SnapshotList(
        current_id=info.current_uid,
        snapshots=[
            Snapshot(
                id=s.uid,
                name=s.name,
                description=s.description,
                created=s.created,
                parent_id=s.parent_uid,
                is_current=s.uid == info.current_uid,
                actionable=info.vmrun_path(s.uid) is not None,
                with_memory=s.with_memory,
                used_by_clones=sorted({_vmx_stem(c) for c in s.clones}),
            )
            for s in info.snapshots
        ],
    )


_DELETE_ENCRYPTED = "Versleutelde VM: verwijder hem in VMware Workstation zelf"
_DELETE_TEMPLATE = "Template-modus staat aan: zet die eerst uit"
_DELETE_NOT_OFF = "Zet de VM eerst uit (ook niet bij suspend of pauze)"


def _delete_has_clones(clones: list[str]) -> str:
    return (
        f"Gekoppelde klonen hebben deze VM nodig ({', '.join(clones)}). Verwijder eerst die klonen."
    )


def _remove_leftovers(vmx: Path) -> None:
    """Na het verwijderen door VMware: onze eigen .vmx-backups en de dan lege map weg.
    Alleen als de .vmx echt weg is, en alleen bestanden die wij zelf maakten."""
    if vmx.exists():
        return
    try:
        for backup in vmx.parent.glob(f"{glob.escape(vmx.name)}.vmm-backup-*"):
            if backup.is_file():
                backup.unlink()
        if vmx.parent.is_dir() and not any(vmx.parent.iterdir()):
            vmx.parent.rmdir()
    except OSError as exc:
        log.warning("Opruimen na verwijderen van %s lukte niet helemaal: %s", vmx.parent, exc)


def _vmx_stem(path: str) -> str:
    """Naam van een VM uit een .vmx-pad (in de .vmsd staan paden, geen namen)."""
    return Path(path.replace("\\", "/")).stem


def _clone_relations(vmx: Path) -> tuple[str | None, list[str]]:
    """(waarvan is deze VM een gekoppelde kloon, welke bestaande gekoppelde klonen hebben
    deze VM nodig), uit de eigen .vmsd."""
    try:
        info = without_missing_clones(read_vmsd(vmx))
    except OSError:
        return None, []
    clones = sorted({_vmx_stem(c) for s in info.snapshots for c in s.clones})
    return _parent_name(info.clone_of), clones


def _parent_name(parents: tuple[str, ...]) -> str | None:
    """Naam van het origineel. We lezen alleen de displayName uit zijn .vmx, verder niets."""
    if not parents:
        return None
    parent = Path(parents[0])
    if parent.suffix.lower() == ".vmx" and parent.is_absolute():
        try:
            name = guest_info(read_vmx(parent))[0]
        except OSError:
            name = None
        if name:
            return name
    return _vmx_stem(parents[0])


def _check_iso(value: str) -> None:
    """Alleen een bestaand .iso-bestand met een volledig pad (geen relatieve paden: VMware
    zou die tegenover de VM-map lezen)."""
    path = Path(value)
    if not path.is_absolute() or path.suffix.lower() != ".iso":
        raise ActionNotAllowed("Geef het volledige pad naar een .iso-bestand")
    if not path.is_file():
        raise ActionNotAllowed(f"ISO niet gevonden: {value}")


def _console_info(vmx: dict[str, str]) -> ConsoleInfo:
    cfg = vnc_config(vmx)
    return ConsoleInfo(
        enabled=cfg.enabled,
        port=cfg.port,
        local_only=cfg.local_only,
        password_known=cfg.password is not None,
        physical_keymap=bool(cfg.keymap_file) and Path(cfg.keymap_file).name == KEYMAP_NAME,
    )


def _explain_failure(action: PowerAction, exc: HypervisorError, *, encrypted: bool) -> str:
    """Fout van VMware + een praktische tip voor de gebruiker."""
    message = f"'{action.value}' mislukt: {exc}"
    if encrypted:
        return (
            f"{message}. Dit is een versleutelde VM: VMware vraagt dan het VM-wachtwoord. "
            "Start of beheer hem in VMware Workstation zelf."
        )
    if action == PowerAction.SHUTDOWN:
        return (
            f"{message}. Netjes afsluiten vereist VMware Tools in de gast; "
            "gebruik anders 'Forceer uit'."
        )
    return message
