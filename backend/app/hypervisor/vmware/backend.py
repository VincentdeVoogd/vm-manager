"""VMwareBackend: combineert vmrest, .vmx-bestanden en de VMware-netwerkconfig."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path

from app.hypervisor.base import (
    ActionFailed,
    ActionNotAllowed,
    ConsoleTarget,
    HypervisorBackend,
    HypervisorError,
    HypervisorUnavailable,
    VMNotFound,
)
from app.hypervisor.vmware.netconfig import NatConfig, VMwareNetConfig
from app.hypervisor.vmware.vmrest import VmrestClient, VmrestVM, VmrestVmnet
from app.hypervisor.vmware.vmrun import Vmrun, normalize_path
from app.hypervisor.vmware.vmx import (
    VmxAdapter,
    VmxWriteError,
    adapters_from_vmx,
    guest_info,
    is_encrypted,
    read_vmx,
    vnc_config,
    write_vmx_keys,
)
from app.models import (
    Adapter,
    ConsoleInfo,
    HostInfo,
    Network,
    NetworkType,
    PowerAction,
    PowerState,
    VMDetail,
    VMSummary,
)
from app.services.console import generate_vnc_password, pick_vnc_port
from app.services.host import host_adapters, host_basics
from app.services.ip_resolver import IpResolver, normalize_mac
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
    ) -> None:
        self.vmrest = vmrest
        self.netconfig = netconfig
        self.vmrun = vmrun
        self._action_locks: dict[str, asyncio.Lock] = {}
        # vmrest GET /vmnet duurt ~2,3 s (gemeten met vmrest 1.3.1) en verandert zelden.
        self._vmnet_cache_seconds = vmnet_cache_seconds
        self._vmnet_cache: tuple[float, list[VmrestVmnet]] | None = None
        self._vmnet_lock = asyncio.Lock()

    async def close(self) -> None:
        await self.vmrest.close()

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
        # Lock: bij gelijktijdige requests maar één trage /vmnet-call.
        async with self._vmnet_lock:
            now = time.monotonic()
            if self._vmnet_cache and now - self._vmnet_cache[0] < self._vmnet_cache_seconds:
                return self._vmnet_cache[1]
            vmnets = await self.vmrest.list_vmnets()  # fouten niet cachen
            self._vmnet_cache = (time.monotonic(), vmnets)
            return vmnets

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
            resolver=IpResolver(leases=self.netconfig.leases(), mac_to_ip=mac_to_ip),
        )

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
                    ip=ctx.resolver.resolve(a.mac, tools_ips, ctx.subnet_of(net_id)),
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
            encrypted = is_encrypted(await asyncio.to_thread(self._read_vmx, vm))
            check_transition(await self._power(vm, _RunningVMs(self.vmrun)), action)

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
                "Zet VNC aan via VMware Workstation (VM Settings → Options → VNC Connections)."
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
        log.info("VNC-instellingen gewijzigd in %s (backup: %s)", path.name, backup.name)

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
            await self._write(path, updates)
            return _console_info(await asyncio.to_thread(self._read_vmx, vm))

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
        state = await self._power(vm, _RunningVMs(self.vmrun))
        if state not in (PowerState.ON, PowerState.PAUSED):
            raise ActionNotAllowed("Start de VM eerst; de console werkt alleen als hij draait")
        # We verbinden altijd via loopback, ook als VMware (verkeerd) op 0.0.0.0 luistert.
        return ConsoleTarget(host="127.0.0.1", port=cfg.port, password=cfg.password)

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
        )


def _console_info(vmx: dict[str, str]) -> ConsoleInfo:
    cfg = vnc_config(vmx)
    return ConsoleInfo(
        enabled=cfg.enabled,
        port=cfg.port,
        local_only=cfg.local_only,
        password_known=cfg.password is not None,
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
