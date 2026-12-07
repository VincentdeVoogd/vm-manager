"""Eigen VNC-toetsentabel voor de console ("fysieke toetsen").

De VNC-server van VMware zet elke ontvangen keysym om naar een scancode met een tabel uit
``C:\\ProgramData\\VMware\\vnckeymap\\<naam>`` (standaard "us"). Shift/AltGr gaan los mee.
De frontend stuurt in de modus "fysieke toetsen" per toets(-plaats) precies de keysym die in
de us-tabel bij die scancode hoort; de toetsenbordindeling van de gast kiest het teken.

Eén scancode heeft in de us-tabel geen keysym: 0x56, de extra toets naast linker-Shift op
ISO-toetsenborden (``<>`` op azerty, ``\\|`` op UK). Daarom maken we een kopie van de us-tabel
waarin ``less``/``greater`` naar 0x56 wijzen, en laten we de .vmx daarnaar verwijzen
(``RemoteDisplay.vnc.keyMapFile``). De tabellen van VMware zelf (bv. nl-be) gebruiken we
bewust niet: daar zitten fouten in (``$`` op de verkeerde toets, gemeten).
"""

from __future__ import annotations

import re
from pathlib import Path

KEYMAP_NAME = "vmm-physical"
ISO_EXTRA_SCANCODE = 0x056
# keysyms die we naar de ISO-toets laten wijzen: less (<) en greater (>)
_ISO_KEYSYMS = {0x003C: "less", 0x003E: "greater"}
_LINE = re.compile(r"^\s*(0x[0-9a-f]+)\s*=\s*(0x[0-9a-f]+)", re.IGNORECASE)


class KeymapError(Exception):
    pass


def build_physical_keymap(us_table: str) -> str:
    """us-tabel van VMware + less/greater op scancode 0x56. Andere regels blijven gelijk."""
    lines = [f"# VM Manager: us-tabel van VMware, met {', '.join(_ISO_KEYSYMS.values())} op 0x056"]
    count = 0
    for raw in us_table.splitlines():
        match = _LINE.match(raw)
        if not match:
            continue  # commentaar/lege regels
        if int(match.group(1), 16) in _ISO_KEYSYMS:
            continue  # vervangen hieronder
        lines.append(raw.strip())
        count += 1
    if count < 100:
        raise KeymapError("De us-toetsentabel van VMware lijkt onvolledig")
    for keysym, name in _ISO_KEYSYMS.items():
        lines.append(f"0x{keysym:04x} = 0x{ISO_EXTRA_SCANCODE:03x} # {name}")
    return "\n".join(lines) + "\n"


def ensure_physical_keymap(vmware_data_dir: Path, target_dir: Path) -> Path:
    """Schrijf (of vernieuw) de tabel in een map van de gebruiker; geeft het pad terug.

    We schrijven nooit in ProgramData; daar lezen we alleen de us-tabel.
    """
    source = vmware_data_dir / "vnckeymap" / "us"
    try:
        content = build_physical_keymap(source.read_text(encoding="utf-8", errors="replace"))
    except OSError as exc:
        raise KeymapError(f"VMware-toetsentabel niet gevonden: {source}") from exc
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / KEYMAP_NAME
    if not target.is_file() or target.read_text(encoding="utf-8") != content:
        target.write_text(content, encoding="utf-8", newline="\n")
    return target
