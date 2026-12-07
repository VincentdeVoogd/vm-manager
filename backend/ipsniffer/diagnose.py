"""Diagnose (als administrator): start vnetsniffer zoals de service het doet en toon de ruwe
eerste regels (repr, ingekort) + wat de parser ervan maakt.

    uv run python -m ipsniffer.diagnose VMnet3
"""

from __future__ import annotations

import ipaddress
import sys
import threading

from app.hypervisor.vmware.registry import read_vmnets
from app.hypervisor.vmware.sniffer import parse_line
from ipsniffer.core import find_vnetsniffer
from ipsniffer.runner import default_popen, sniffer_args

MAX_LINES = 8
TIMEOUT = 20.0


def main() -> None:
    # De naam gaat letterlijk naar vnetsniffer (om schrijfwijzen te kunnen proberen).
    name = sys.argv[1] if len(sys.argv) > 1 else "VMnet3"
    reg = read_vmnets().get(name.lower())
    subnet: ipaddress.IPv4Network | None = reg.subnet if reg else None
    args = [*sniffer_args(find_vnetsniffer(), "x")[:-1], name]
    print("start:", args[1:])
    proc = default_popen(args)
    timer = threading.Timer(TIMEOUT, proc.kill)
    timer.start()
    try:
        assert proc.stdout is not None
        for i, raw in enumerate(proc.stdout):
            print(repr(raw[:110]))
            print("   ->", parse_line(raw.decode("ascii", errors="replace"), subnet))
            if i + 1 >= MAX_LINES:
                break
    finally:
        timer.cancel()
        proc.kill()
        print("exitcode:", proc.wait(timeout=5))


if __name__ == "__main__":
    main()
