"""Startpunt voor de desktop-app: de backend als 'sidecar' van het Tauri-venster.

Tauri kiest een vrije poort en een willekeurig token, en start dit programma met:

    vmm-backend.exe --port 51234 --parent-pid 4321
    (env: VMM_API_TOKEN=..., VMM_CORS_ORIGINS=["http://tauri.localhost"])

Het token gaat via de environment, niet via de commandline: argumenten zijn voor elk proces
op de pc zichtbaar (taakbeheer), environment-variabelen van een ander proces niet zomaar.

Stopt het venster onverwacht (crash, taakbeheer), dan stopt de backend zichzelf ook, zodat er
geen wees-proces met open poort achterblijft.
"""

from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import re
import sys
import threading
import time
from pathlib import Path

import psutil

log = logging.getLogger("vmm.desktop")

HOST = "127.0.0.1"  # nooit 0.0.0.0


def watch_parent(pid: int, interval: float = 1.0, exit_fn=os._exit) -> threading.Thread:
    """Stop dit proces zodra het ouderproces (het Tauri-venster) weg is."""

    def run() -> None:
        try:
            parent = psutil.Process(pid)
            started = parent.create_time()
        except psutil.NoSuchProcess:
            exit_fn(0)
            return
        while True:
            time.sleep(interval)
            try:
                # Zelfde PID maar ander starttijdstip = PID hergebruikt, dus ouder is weg.
                alive = parent.is_running() and parent.create_time() == started
            except psutil.NoSuchProcess:
                alive = False
            if not alive:
                log.info("Venster is gesloten; backend stopt")
                exit_fn(0)
                return

    thread = threading.Thread(target=run, name="parent-watch", daemon=True)
    thread.start()
    return thread


def log_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "VM Manager" / "logs"


_SECRET_QUERY = re.compile(r"((?:ticket|token)=)[^&\s\"']+", re.IGNORECASE)


class RedactSecrets(logging.Filter):
    """Haalt tickets/tokens uit logregels (uvicorn logt bv. de WebSocket-URL met ticket)."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        redacted = _SECRET_QUERY.sub(r"\1***", message)
        if redacted != message:
            record.msg, record.args = redacted, None
        return True


def setup_logging(directory: Path | None = None) -> Path:
    """Logbestand per gebruiker (max 3 x 1 MB). Als venster-app (PyInstaller --noconsole)
    zijn stdout/stderr None; uvicorn en print() zouden daarop crashen."""
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))  # noqa: SIM115
    directory = directory or log_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "backend.log"
    handler = logging.handlers.RotatingFileHandler(
        path, maxBytes=1_000_000, backupCount=2, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    handler.addFilter(RedactSecrets())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # anders elke vmrest-poll in de log
    return path


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="vmm-backend", description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--parent-pid", type=int, default=None)
    args = parser.parse_args(argv)
    if not 1024 <= args.port <= 65535:
        parser.error("--port moet tussen 1024 en 65535 liggen")
    return args


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    if not os.environ.get("VMM_API_TOKEN"):
        # Zonder vast token zou de frontend het niet kennen; weiger liever dan te gokken.
        sys.exit("VMM_API_TOKEN ontbreekt (wordt door de desktop-app meegegeven)")
    os.environ.setdefault("VMM_VMREST_AUTOSTART", "true")
    # Voor "openen in browser": het adres waarop deze backend ook de frontend serveert
    # (alleen actief als de desktop-app VMM_STATIC_DIR meegeeft).
    os.environ["VMM_PUBLIC_ORIGIN"] = f"http://{HOST}:{args.port}"

    setup_logging()
    if args.parent_pid:
        watch_parent(args.parent_pid)

    try:
        import uvicorn

        from app.main import app

        # log_config=None: uvicorn logt via onze root-logger (het bestand), niet naar stdout.
        # ws_per_message_deflate=False: geen compressie op WebSockets. Alles is lokaal, dus
        # comprimeren spaart niets uit en kost per beeldupdate rekentijd (= vertraging).
        uvicorn.run(
            app,
            host=HOST,
            port=args.port,
            log_config=None,
            access_log=False,
            ws_per_message_deflate=False,
        )
    except Exception:
        log.exception("Backend gestopt door een fout")
        raise


if __name__ == "__main__":
    main()
