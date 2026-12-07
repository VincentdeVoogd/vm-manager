"""Windows-service rond SnifferCore (pywin32). Ook startbaar als console om te testen:

    uv run --group helper python -m ipsniffer.service --console   (in een admin-PowerShell)

De toegelaten gebruiker (wie de pipe mag lezen) staat in het register, gezet door
install-ipsniffer.ps1: ``HKLM\\SYSTEM\\CurrentControlSet\\Services\\<naam>\\Parameters``,
waarde ``AllowedUserSid``. Alleen administrators kunnen dat wijzigen.
"""

from __future__ import annotations

import ctypes
import logging
import sys
import threading
import winreg

import servicemanager
import win32api
import win32security
import win32service
import win32serviceutil

from app.hypervisor.vmware.sniffer import SERVICE_NAME
from ipsniffer.core import SnifferCore, find_vnetsniffer

log = logging.getLogger("ipsniffer")


class EventLogHandler(logging.Handler):
    """Logregels naar het Windows-logboek (Logboeken > Toepassing)."""

    def emit(self, record: logging.LogRecord) -> None:
        msg = self.format(record)
        if record.levelno >= logging.ERROR:
            servicemanager.LogErrorMsg(msg)
        elif record.levelno >= logging.WARNING:
            servicemanager.LogWarningMsg(msg)
        else:
            servicemanager.LogInfoMsg(msg)


def allowed_user_sid() -> str:
    key_path = rf"SYSTEM\CurrentControlSet\Services\{SERVICE_NAME}\Parameters"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path) as key:
        value, _ = winreg.QueryValueEx(key, "AllowedUserSid")
    return str(value)


def current_user_sid() -> str:
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32security.TOKEN_QUERY)
    sid, _ = win32security.GetTokenInformation(token, win32security.TokenUser)
    return win32security.ConvertSidToStringSid(sid)


class IpSnifferService(win32serviceutil.ServiceFramework):
    _svc_name_ = SERVICE_NAME
    _svc_display_name_ = "VM Manager IP-sniffer"
    _svc_description_ = (
        "Luistert passief mee op de VMware-netwerken en onthoudt welk MAC-adres welk IP "
        "gebruikt, voor VM Manager. Alleen-lezen pipe voor één gebruiker."
    )

    def __init__(self, args: list[str]) -> None:
        super().__init__(args)
        self.stop_event = threading.Event()

    def SvcStop(self) -> None:  # noqa: N802 - naam opgelegd door pywin32
        self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
        self.stop_event.set()

    def SvcDoRun(self) -> None:  # noqa: N802
        logging.basicConfig(level=logging.INFO, handlers=[EventLogHandler()])
        try:
            core = SnifferCore(find_vnetsniffer())
            core.run(self.stop_event, allowed_user_sid())
        except Exception:
            log.exception("IP-sniffer gestopt door een fout")
            raise


def main() -> None:
    if "--console" in sys.argv[1:]:
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
        stop = threading.Event()
        core = SnifferCore(find_vnetsniffer())
        sid = current_user_sid()
        log.info("Console-modus; pipe leesbaar voor %s. Ctrl+C om te stoppen.", sid)
        if not ctypes.windll.shell32.IsUserAnAdmin():
            log.warning("Geen administrator: vnetsniffer zal meteen stoppen (code -1).")
        # Geen SYSTEM in een console: dan moet jijzelf extra pipe-instanties mogen maken.
        worker = threading.Thread(target=core.run, args=(stop, sid, sid), daemon=True)
        worker.start()
        try:
            while worker.is_alive():
                worker.join(timeout=10)
                st = core.supervisor.status()
                n = len(core.table.snapshot())
                log.info(
                    "%d waarnemingen; %s",
                    n,
                    ", ".join(f"{v}: {s['lines']} regels" for v, s in st.items()),
                )
        except KeyboardInterrupt:
            stop.set()
            worker.join(timeout=10)
        return
    # Gestart door de Service Control Manager.
    servicemanager.Initialize()
    servicemanager.PrepareToHostSingle(IpSnifferService)
    servicemanager.StartServiceCtrlDispatcher()


if __name__ == "__main__":
    main()
