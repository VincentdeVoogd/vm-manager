"""Eigen VNC-toetsentabel voor de modus 'fysieke toetsen'."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.hypervisor.vmware.backend import VMwareBackend
from app.hypervisor.vmware.keymap import (
    KEYMAP_NAME,
    KeymapError,
    build_physical_keymap,
    ensure_physical_keymap,
)
from app.hypervisor.vmware.netconfig import VMwareNetConfig
from app.hypervisor.vmware.vmrest import VmrestClient
from tests.vmware_fixtures import BASE, KALI

# Stukje uit het formaat van C:\ProgramData\VMware\vnckeymap\us (WS 17+)
US_HEAD = """0xff1b = 0x001 # Escape
0x0031 = 0x002 # 1
0x0021 = 0x002 # exclam
0X003c = 0x033 # less
0x002c = 0x033 # comma
0x003e = 0x034 # greater
"""


def _us_table() -> str:
    # Genoeg regels om als volledige tabel door te gaan
    filler = "".join(f"0x{0x1000 + i:04x} = 0x0{i % 80 + 1:02x} # x{i}\n" for i in range(120))
    return US_HEAD + filler


def _parse(table: str) -> dict[int, list[int]]:
    out: dict[int, list[int]] = {}
    for line in table.splitlines():
        m = re.match(r"(0x[0-9a-f]+) = (0x[0-9a-f]+)", line, re.I)
        if m:
            out.setdefault(int(m.group(1), 16), []).append(int(m.group(2), 16))
    return out


def test_less_and_greater_go_to_iso_key() -> None:
    table = _parse(build_physical_keymap(_us_table()))
    assert table[0x3C] == [0x56] and table[0x3E] == [0x56]  # één keer, op de ISO-toets
    assert table[0x2C] == [0x33] and table[0x31] == [0x02]  # rest ongewijzigd


def test_incomplete_table_is_refused() -> None:
    with pytest.raises(KeymapError):
        build_physical_keymap(US_HEAD)


def test_ensure_writes_only_in_target(tmp_path: Path) -> None:
    data = tmp_path / "ProgramData"
    (data / "vnckeymap").mkdir(parents=True)
    (data / "vnckeymap" / "us").write_text(_us_table(), encoding="utf-8")
    before = sorted(p.name for p in (data / "vnckeymap").iterdir())

    path = ensure_physical_keymap(data, tmp_path / "app" / "vnckeymap")
    assert path.name == KEYMAP_NAME and path.is_file()
    assert sorted(p.name for p in (data / "vnckeymap").iterdir()) == before
    # Tweede keer: zelfde inhoud, geen fout
    assert ensure_physical_keymap(data, tmp_path / "app" / "vnckeymap") == path

    with pytest.raises(KeymapError):
        ensure_physical_keymap(tmp_path / "leeg", tmp_path / "x")


def _set_off(mock) -> None:
    mock.get(f"/vms/{KALI}/power").respond(json={"power_state": "poweredOff"})


async def test_enable_console_links_keymap(fixtures, mock_vmrest, vm_dir, tmp_path) -> None:
    keymap = tmp_path / KEYMAP_NAME
    keymap.write_text("x")
    backend = VMwareBackend(
        VmrestClient(BASE, ("u", "p")), VMwareNetConfig(fixtures, fixtures), keymap=lambda: keymap
    )
    _set_off(mock_vmrest)
    info = await backend.enable_console(KALI)
    assert info.physical_keymap
    assert f'RemoteDisplay.vnc.keyMapFile = "{keymap}"' in (vm_dir / "kali.vmx").read_text(
        encoding="utf-8"
    )


async def test_enable_console_without_keymap_still_works(fixtures, mock_vmrest, vm_dir) -> None:
    def broken() -> Path:
        raise KeymapError("weg")

    backend = VMwareBackend(
        VmrestClient(BASE, ("u", "p")), VMwareNetConfig(fixtures, fixtures), keymap=broken
    )
    _set_off(mock_vmrest)
    info = await backend.enable_console(KALI)
    assert info.enabled and not info.physical_keymap
    assert "keyMapFile" not in (vm_dir / "kali.vmx").read_text(encoding="utf-8")
