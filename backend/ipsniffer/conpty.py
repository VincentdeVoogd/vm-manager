"""vnetsniffer starten in een onzichtbare console (Windows ConPTY via pywinpty).

Waarom: schrijft een C-programma naar een pipe, dan buffert het zijn uitvoer in blokken van
enkele KB. Op een stil VMnet kwamen waarnemingen zo minutenlang niet door (gemeten: 5 pings
op VMnet11 → 0 regels). In een console schrijft het elke regel meteen.

Bewust ``winpty.PTY`` en niet ``winpty.PtyProcess``: die laatste opent intern een TCP-socket op
127.0.0.1 en aanvaardt de eerste verbinding. Een ander lokaal programma zou daar valse regels
in kunnen schuiven, in een service die als SYSTEM draait.

ConPTY voegt stuurcodes toe (``ESC[?7l``, ``ESC[c``…) en eindigt regels met ``\\r\\r\\n``.
``ConsoleLines`` maakt daar weer gewone regels van.
"""

from __future__ import annotations

import contextlib
import re
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

COLS = 2000  # breed genoeg: ConPTY zou langere regels afbreken (vnetsniffer: < 300 tekens)
ROWS = 50
MAX_LINE = 16_384  # een "regel" zonder einde die langer is, gooien we weg

_OSC = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
_CSI = re.compile(r"\x1b\[([0-9;?]*)([@-~])")
_ESC2 = re.compile(r"\x1b[@-Z\\-_]")


def _csi(match: re.Match[str]) -> str:
    # Cursor vooruit (C) en tekens wissen (X) staan voor spaties: ConPTY kan een reeks
    # spaties zo inkorten. Al de rest (kleuren, cursor tonen, vragen) weglaten.
    if match.group(2) in "CX":
        params = match.group(1)
        return " " * (int(params) if params.isdigit() and int(params) <= COLS else 1)
    return ""


def clean_line(text: str) -> str:
    text = _OSC.sub("", text)
    text = _CSI.sub(_csi, text)
    text = _ESC2.sub("", text)
    return text.replace("\r", "").replace("\x1b", "")


class ConsoleLines:
    """Stukken console-uitvoer → volledige, opgeschoonde regels."""

    def __init__(self) -> None:
        self._buf = ""

    def feed(self, chunk: str) -> list[str]:
        self._buf += chunk
        *complete, self._buf = self._buf.split("\n")
        if len(self._buf) > MAX_LINE:
            self._buf = ""
        return [line for raw in complete if (line := clean_line(raw)).strip()]


def require_open_console() -> None:
    """pywinpty's conpty.dll start OpenConsole.exe uit zijn eigen map. Ontbreekt dat, dan
    valt het terug op conhost.exe en krijgen de processen meteen een Ctrl+C (0xC000013A,
    gemeten). Liever een duidelijke fout dan stil niets zien."""
    import winpty

    exe = Path(winpty.__file__).parent / "OpenConsole.exe"
    if not exe.is_file():
        raise OSError(f"OpenConsole.exe ontbreekt naast pywinpty: {exe}")


class ConptyProcess:
    """Gedraagt zich voor de runner als ``subprocess.Popen``: ``stdout`` geeft bytes-regels."""

    def __init__(self, args: list[str]) -> None:
        import winpty

        require_open_console()
        self._pty = winpty.PTY(COLS, ROWS, backend=winpty.Backend.ConPTY)
        cmdline = " " + subprocess.list2cmdline(args[1:])
        if not self._pty.spawn(args[0], cmdline):
            raise OSError(f"Starten in ConPTY mislukt: {args[0]}")
        self.pid: int = self._pty.pid
        self._lower_priority()
        self.stdout = self._lines()

    def _lower_priority(self) -> None:
        import psutil

        with contextlib.suppress(psutil.Error):
            psutil.Process(self.pid).nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)

    def _lines(self) -> Iterator[bytes]:
        import winpty

        splitter = ConsoleLines()
        while True:
            try:
                chunk = self._pty.read(blocking=True)
            except winpty.WinptyError:
                return
            for line in splitter.feed(chunk):
                yield line.encode("ascii", errors="replace") + b"\n"
            if self._pty.iseof() or (not chunk and not self._pty.isalive()):
                return

    def wait(self, timeout: float | None = None) -> int:
        deadline = None if timeout is None else time.monotonic() + timeout
        while self._pty.isalive():
            if deadline is not None and time.monotonic() > deadline:
                raise subprocess.TimeoutExpired(str(self.pid), timeout or 0)
            time.sleep(0.05)
        return int(self._pty.get_exitstatus() or 0)

    def terminate(self) -> None:
        self.kill()

    def kill(self) -> None:
        import psutil

        with contextlib.suppress(psutil.Error):
            psutil.Process(self.pid).kill()
