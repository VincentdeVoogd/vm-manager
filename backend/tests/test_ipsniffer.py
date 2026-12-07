"""IP-sniffer: tabel, runner (nep-vnetsniffer), pipe-server ↔ backend-client (echt, Windows)."""

from __future__ import annotations

import io
import ipaddress
import json
import sys
import threading
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psutil
import pytest

from app.hypervisor.vmware.registry import RegistryVmnet, parse_vmnets
from app.hypervisor.vmware.sniffer import PROTOCOL_VERSION, Sighting
from app.services.ip_sniffer import (
    IpSnifferClient,
    SnifferError,
    SnifferState,
    parse_payload,
    read_pipe,
)
from ipsniffer.core import SnifferCore
from ipsniffer.runner import NetworkSniffer, Supervisor, networks_to_watch
from ipsniffer.table import SightingTable

FIXTURE = Path(__file__).parent / "fixtures" / "vnetsniffer-vmnet3.txt"
T0 = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
VM_MAC = "00:0c:29:00:1a:37"


# --- register ------------------------------------------------------------------------------


def test_parse_registry() -> None:
    reg = parse_vmnets(
        {
            "vmnet11": {
                "DisplayName": "192.168.3.0            ",
                "IPSubnetAddress": "192.168.3.0",
                "IPSubnetMask": "255.255.255.0",
            },
            "vmnet1": {"IPSubnetAddress": "192.168.163.0"},  # geen masker → /24
            "vmnet9": {"DisplayName": "VMnet9"},
            "vmnet2": {"IPSubnetAddress": "kapot"},
            "Adapter": {},
        }
    )
    assert reg["vmnet11"] == RegistryVmnet(
        "vmnet11", "192.168.3.0", ipaddress.IPv4Network("192.168.3.0/24")
    )
    assert reg["vmnet1"].subnet == ipaddress.IPv4Network("192.168.163.0/24")
    assert reg["vmnet9"].subnet is None
    assert reg["vmnet2"].subnet is None
    assert "adapter" not in reg
    # Alleen gevraagde VMnets die in het register staan (of VMnet0); subnet mag ontbreken.
    assert networks_to_watch(reg, ["vmnet11", "vmnet0", "vmnet9", "vmnet42", "../vmnet3"]) == {
        "vmnet0": None,
        "vmnet11": ipaddress.IPv4Network("192.168.3.0/24"),
        "vmnet9": None,
    }


# --- tabel ---------------------------------------------------------------------------------


def test_table_only_vmware_macs_and_refreshes() -> None:
    t = SightingTable()
    assert not t.add("vmnet0", Sighting("a4:83:e7:11:22:33", "192.168.1.20", "arp"), T0)
    assert t.add("vmnet3", Sighting(VM_MAC, "192.168.92.138", "ip"), T0)
    assert t.add("vmnet3", Sighting(VM_MAC, "192.168.92.138", "arp"), T0 + timedelta(minutes=5))
    [e] = t.snapshot(T0 + timedelta(minutes=5))
    assert (e.first_seen, e.last_seen, e.via) == (T0, T0 + timedelta(minutes=5), "arp")


def test_table_expires_and_is_bounded() -> None:
    t = SightingTable(max_age=timedelta(minutes=10), max_entries=3)
    for i in range(5):
        t.add("vmnet3", Sighting(VM_MAC, f"192.168.92.{10 + i}", "arp"), T0 + timedelta(minutes=i))
    assert [e.ip for e in t.snapshot(T0 + timedelta(minutes=4))] == [
        "192.168.92.12",
        "192.168.92.13",
        "192.168.92.14",
    ]
    assert [e.ip for e in t.snapshot(T0 + timedelta(minutes=13, seconds=1))] == ["192.168.92.14"]


# --- runner met nep-proces -----------------------------------------------------------------


class FakeProc:
    def __init__(self, data: bytes, code: int = 0) -> None:
        self.stdout = io.BytesIO(data)
        self.code = code
        self.terminated = False

    def wait(self, timeout: float | None = None) -> int:
        return self.code

    def terminate(self) -> None:
        self.terminated = True

    def kill(self) -> None:
        pass


def test_network_sniffer_reads_capture() -> None:
    calls: list[list[str]] = []

    def popen(args: list[str]) -> FakeProc:
        calls.append(args)
        return FakeProc(FIXTURE.read_bytes(), code=-1)

    table = SightingTable()
    s = NetworkSniffer(
        "vmnet3", ipaddress.IPv4Network("192.168.92.0/24"), Path("C:/vnetsniffer.exe"), table, popen
    )
    s.run_once()
    assert calls == [[str(Path("C:/vnetsniffer.exe")), "/e", "VMnet3"]]
    # Host-adapter en NAT-gateway zijn ook VMware-MAC's (00:50:56); die horen bij geen VM,
    # dus onschuldig. Het afgebroken laatste stuk geeft niets.
    assert {(e.mac, e.ip) for e in table.snapshot()} == {
        (VM_MAC, "192.168.92.138"),
        ("00:50:56:fe:d0:bf", "192.168.92.2"),
        ("00:50:56:c0:00:03", "192.168.92.1"),
    }
    assert s.status.lines == 6 and s.status.starts == 1 and s.status.last_exit == -1
    assert not s.status.running


def test_network_sniffer_backoff_and_stop() -> None:
    waits: list[float] = []

    def sleep(seconds: float) -> bool:
        waits.append(seconds)
        return len(waits) >= 4  # na 4 keer stoppen

    s = NetworkSniffer(
        "vmnet5", None, Path("x.exe"), SightingTable(), lambda a: FakeProc(b""), sleep=sleep
    )
    s.run()
    assert waits == [5.0, 10.0, 20.0, 40.0]
    assert s.status.starts == 4


def test_supervisor_follows_registry() -> None:
    reg: dict[str, RegistryVmnet] = {
        "vmnet3": RegistryVmnet("vmnet3", None, ipaddress.IPv4Network("192.168.92.0/24"))
    }
    blocker = threading.Event()

    class BlockingProc(FakeProc):
        def __init__(self) -> None:
            super().__init__(b"")
            self.stdout = self  # type: ignore[assignment]

        def __iter__(self):  # type: ignore[no-untyped-def]
            blocker.wait(5)
            return iter(())

    sup = Supervisor(Path("x.exe"), SightingTable(), lambda a: BlockingProc())
    try:
        sup.sync(networks_to_watch(reg, ["vmnet0", "vmnet3"]))
        assert set(sup.sniffers) == {"vmnet0", "vmnet3"}
        del reg["vmnet3"]
        reg["vmnet11"] = RegistryVmnet("vmnet11", None, ipaddress.IPv4Network("192.168.3.0/24"))
        blocker.set()
        sup.sync(networks_to_watch(reg, ["vmnet3", "vmnet11"]))
        assert set(sup.sniffers) == {"vmnet11"}
    finally:
        blocker.set()
        sup.stop()


# --- payload en client ---------------------------------------------------------------------


def test_payload_roundtrip() -> None:
    table = SightingTable()
    table.add("vmnet3", Sighting(VM_MAC, "192.168.92.138", "arp"))
    core = SnifferCore(Path("x.exe"), read_registry=dict, table=table)
    snap = parse_payload(core.payload())
    assert snap.version == PROTOCOL_VERSION
    assert [(s.network, s.mac, s.ip) for s in snap.sightings] == [
        ("vmnet3", VM_MAC, "192.168.92.138")
    ]


@pytest.mark.parametrize("raw", [b"geen json", json.dumps({"version": 99, "generated": "x"})])
def test_bad_payload(raw: bytes | str) -> None:
    with pytest.raises(SnifferError):
        parse_payload(raw if isinstance(raw, bytes) else raw.encode())


async def test_client_states() -> None:
    assert (await IpSnifferClient(lambda: None).read()).state == SnifferState.NOT_INSTALLED

    def broken() -> bytes:
        raise SnifferError("Pipe wordt aangeboden door een onbekend programma: C:\\evil.exe")

    r = await IpSnifferClient(broken).read()
    assert r.state == SnifferState.ERROR and "onbekend programma" in (r.detail or "")


# --- echte named pipe (Windows) ------------------------------------------------------------

windows = pytest.mark.skipif(sys.platform != "win32", reason="named pipes: alleen Windows")


@pytest.fixture
def pipe_server():  # type: ignore[no-untyped-def]
    from ipsniffer.pipe import PipeServer
    from ipsniffer.service import current_user_sid

    name = rf"\\.\pipe\vmm-test-{uuid.uuid4().hex}"
    me = current_user_sid()
    # In de test draait de server als jezelf (in het echt: SYSTEM).
    server = PipeServer(me, lambda: b'{"hallo":1}', name=name, server_sid=me)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    assert server.ready.wait(5)
    yield name, server
    server.stop()
    t.join(timeout=5)
    assert not t.is_alive()


@windows
def test_pipe_roundtrip(pipe_server) -> None:  # type: ignore[no-untyped-def]
    name, _ = pipe_server
    for _ in range(3):  # meerdere keren na elkaar
        assert read_pipe(name, expected_exe=Path(psutil.Process().exe())) == b'{"hallo":1}'


@windows
def test_pipe_from_unknown_program_is_refused(pipe_server) -> None:  # type: ignore[no-untyped-def]
    name, _ = pipe_server
    with pytest.raises(SnifferError, match="onbekend programma"):
        read_pipe(name, expected_exe=Path("C:/Program Files/VM Manager/ipsniffer/vmm.exe"))


@windows
def test_second_server_cannot_take_the_name(pipe_server) -> None:  # type: ignore[no-untyped-def]
    from ipsniffer.pipe import FILE_FLAG_FIRST_PIPE_INSTANCE, PipeServer
    from ipsniffer.service import current_user_sid

    name, _ = pipe_server
    me = current_user_sid()
    # Omgekeerd: de service weigert te starten als de naam al bestaat (wie hem ook bezet).
    import pywintypes
    import win32pipe

    with pytest.raises(pywintypes.error) as exc:
        win32pipe.CreateNamedPipe(
            name,
            win32pipe.PIPE_ACCESS_OUTBOUND | FILE_FLAG_FIRST_PIPE_INSTANCE,
            win32pipe.PIPE_TYPE_BYTE,
            4,
            0,
            0,
            0,
            None,
        )
    assert exc.value.winerror == 5
    assert PipeServer(me, bytes, name=name, server_sid=me)  # aanmaken mag, pas serve_forever faalt


@windows
def test_missing_pipe_is_none() -> None:
    assert read_pipe(rf"\\.\pipe\vmm-bestaat-niet-{uuid.uuid4().hex}") is None


def test_bad_sid_is_refused() -> None:
    from ipsniffer.pipe import pipe_sddl

    assert pipe_sddl("S-1-5-21-1-2-3-1001") == "D:P(A;;GA;;;SY)(A;;GR;;;S-1-5-21-1-2-3-1001)"
    for bad in ["S-1-1-0", "S-1-5-21-1-2-3-1001)(A;;GA;;;WD", "WD", "SY"]:
        with pytest.raises(ValueError):
            pipe_sddl(bad)


# --- ConPTY en "alleen als er een VM draait" -----------------------------------------------


def test_console_lines_cleans_conpty_output() -> None:
    from ipsniffer.conpty import ConsoleLines

    lines = ConsoleLines()
    # Echte vorm (gemeten): stuurcodes vooraan, regels op \r\r\n, stukken midden in een regel.
    assert lines.feed("\x1b[1t\x1b[c\x1b[?1004h\x1b[?9001h\x1b[?7l\x1b[?7h") == []
    assert lines.feed("len   43 src 00:0c:29:00:1a:37 dst 00:50:56:fe:d0:bf IP s") == []
    out = lines.feed("rc 192.168.92.138  dst 192.168.92.2    ICMP ping\r\r\n\rARP x\x1b[3Cy\r\n")
    assert out == [
        "len   43 src 00:0c:29:00:1a:37 dst 00:50:56:fe:d0:bf IP src 192.168.92.138  "
        "dst 192.168.92.2    ICMP ping",
        "ARP x   y",  # cursor 3 vooruit = 3 spaties
    ]
    # Titel (OSC) en kleuren weg; lege regels overslaan.
    assert lines.feed("\x1b]0;C:\vnetsniffer.exe\x07\x1b[32mok\x1b[0m\r\n\r\n") == ["ok"]


def test_console_lines_drops_endless_line() -> None:
    from ipsniffer.conpty import MAX_LINE, ConsoleLines

    lines = ConsoleLines()
    assert lines.feed("x" * (MAX_LINE + 1)) == []
    assert lines.feed("kort\n") == ["kort"]


@windows
def test_conpty_process_streams_lines() -> None:
    pytest.importorskip("winpty")
    from ipsniffer.conpty import ConptyProcess

    cmd = str(Path(r"C:\Windows\System32\cmd.exe"))
    proc = ConptyProcess([cmd, "/c", "echo len   43 a  b& echo tweede"])
    assert proc.stdout is not None
    assert list(proc.stdout) == [b"len   43 a  b\n", b"tweede\n"]
    assert proc.wait(timeout=5) == 0


def test_only_sniff_while_vms_run() -> None:
    reg = {"vmnet3": RegistryVmnet("vmnet3", None, ipaddress.IPv4Network("192.168.92.0/24"))}
    started: list[list[str]] = []
    blocker = threading.Event()

    class BlockingProc(FakeProc):
        def __init__(self) -> None:
            super().__init__(b"")
            self.stdout = self  # type: ignore[assignment]

        def __iter__(self):  # type: ignore[no-untyped-def]
            blocker.wait(5)
            return iter(())

    def popen(args: list[str]) -> BlockingProc:
        started.append(args)
        return BlockingProc()

    nets: set[str] | None = None  # None = geen VM aan
    core = SnifferCore(
        Path("x.exe"), read_registry=lambda: reg, popen=popen, vm_networks=lambda r: nets
    )
    try:
        assert core.step(first=True)  # geen VM: niets starten
        assert started == [] and core.supervisor.sniffers == {}
        assert json.loads(core.payload())["active"] is False
        assert not core.step()  # niets veranderd
        nets = {"vmnet3"}
        assert core.step()
        assert set(core.supervisor.sniffers) == {"vmnet3"}  # niet alle VMnets
        assert json.loads(core.payload())["active"] is True
        assert not core.step()
        nets = set()  # VM aan, maar alleen op een LAN segment of versleuteld
        blocker.set()
        assert core.step()
        assert core.supervisor.sniffers == {}
        assert json.loads(core.payload())["active"] is True
        nets = None  # laatste VM uit
        assert core.step()
        assert json.loads(core.payload())["active"] is False
    finally:
        blocker.set()
        core.supervisor.stop()


@windows
def test_conpty_requires_open_console(monkeypatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    winpty = pytest.importorskip("winpty")
    from ipsniffer.conpty import ConptyProcess, require_open_console

    require_open_console()  # in de venv staat hij er
    monkeypatch.setattr(winpty, "__file__", str(tmp_path / "__init__.py"))
    with pytest.raises(OSError, match="OpenConsole.exe ontbreekt"):
        ConptyProcess([r"C:\Windows\System32\cmd.exe", "/c", "echo x"])


# --- VMnets van draaiende VM's -------------------------------------------------------------


def _reg() -> dict[str, RegistryVmnet]:
    net = ipaddress.IPv4Network
    return {
        "vmnet1": RegistryVmnet("vmnet1", None, net("192.168.163.0/24")),
        "vmnet3": RegistryVmnet("vmnet3", None, net("192.168.92.0/24"), nat=True),
        "vmnet8": RegistryVmnet("vmnet8", None, None),
        "vmnet11": RegistryVmnet("vmnet11", None, net("192.168.3.0/24")),
    }


def test_vmnets_for_vmx() -> None:
    from ipsniffer.vm_networks import vmnets_for_vmx

    vmx = {
        "ethernet0.present": "TRUE",
        "ethernet0.connectiontype": "nat",  # → het NAT-VMnet uit het register, niet vmnet8
        "ethernet1.present": "TRUE",
        "ethernet1.connectiontype": "custom",
        "ethernet1.vnet": "VMnet11",
        "ethernet2.present": "TRUE",  # geen connectionType = bridged
        "ethernet3.present": "TRUE",
        "ethernet3.connectiontype": "hostonly",
        "ethernet4.present": "TRUE",
        "ethernet4.connectiontype": "pvn",
        "ethernet5.present": "FALSE",
        "ethernet5.connectiontype": "custom",
        "ethernet5.vnet": "VMnet8",
        "ethernet6.present": "TRUE",
        "ethernet6.connectiontype": "custom",
        "ethernet6.vnet": "VMnet99",  # niet in het register: negeren
        "ethernet7.present": "TRUE",
        "ethernet7.connectiontype": "custom",
        "ethernet7.vnet": "VMnet8",
        "ethernet7.startconnected": "FALSE",  # niet verbonden: negeren
    }
    assert vmnets_for_vmx(vmx, _reg()) == {"vmnet3", "vmnet11", "vmnet0", "vmnet1"}
    assert vmnets_for_vmx({**vmx, "encryption.keysafe": "x"}, _reg()) == set()


def test_read_vmx_limited(tmp_path: Path) -> None:
    from ipsniffer.vm_networks import MAX_VMX_BYTES, read_vmx_limited

    ok = tmp_path / "a.vmx"
    ok.write_text('ethernet0.present = "TRUE"\n', encoding="utf-8")
    assert read_vmx_limited(ok) == {"ethernet0.present": "TRUE"}
    big = tmp_path / "b.vmx"
    big.write_bytes(b"#" * (MAX_VMX_BYTES + 1))
    assert read_vmx_limited(big) is None
    other = tmp_path / "c.txt"
    other.write_text('ethernet0.present = "TRUE"\n', encoding="utf-8")
    assert read_vmx_limited(other) is None
    assert read_vmx_limited(tmp_path / "weg.vmx") is None


def test_vmx_from_cmdline_and_trusted_exe() -> None:
    from ipsniffer.vm_networks import _trusted_vmx_exe, vmx_from_cmdline

    # Echte opdrachtregel (WS 26.0.1)
    cmd = [
        r"C:\Program Files\VMware\VMware Workstation\x64\vmware-vmx.exe",
        "-T",
        "querytoken",
        "-@",
        r"pipe=\.\pipe\vmx7fc87779414c9e7d;msgs=no",
        r"C:\Users\x\Documents\Virtual Machines\pfsense - two\pfsense - two.vmx",
    ]
    assert vmx_from_cmdline(cmd) == Path(cmd[-1])
    assert vmx_from_cmdline(cmd[:-1]) is None
    pf = [Path(r"C:\Program Files")]
    assert _trusted_vmx_exe(cmd[0], pf)
    assert not _trusted_vmx_exe(r"C:\Users\x\vmware-vmx.exe", pf)  # nagemaakt
    assert not _trusted_vmx_exe(r"C:\Program Files\VMware\evil.exe", pf)
