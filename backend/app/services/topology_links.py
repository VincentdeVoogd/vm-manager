"""Zelf getekende verbindingen in de topologie (bv. "pfSense one ↔ pfSense two: Tailscale").

VM Manager kan een tunnel binnen de VM's niet zien; je tekent hem dus zelf. Bewaard als klein
JSON-bestand per gebruiker (%LOCALAPPDATA%\\VM Manager\\topology-links.json), zodat de desktop-app
en de browser dezelfde lijntjes tonen.
"""

from __future__ import annotations

import contextlib
import json
import logging
import secrets
import threading
from pathlib import Path

from pydantic import BaseModel, Field, TypeAdapter, ValidationError, field_validator

from app.hypervisor.base import VM_ID_PATTERN
from app.hypervisor.vmware.vmx import replace_with_retry

log = logging.getLogger(__name__)

MAX_LINKS = 100


class TopologyLinkIn(BaseModel):
    a: str = Field(pattern=VM_ID_PATTERN, description="vmrest-id van de ene VM")
    b: str = Field(pattern=VM_ID_PATTERN, description="vmrest-id van de andere VM")
    label: str = Field(default="Tailscale", min_length=1, max_length=40)

    @field_validator("label")
    @classmethod
    def _printable(cls, value: str) -> str:
        value = value.strip()
        if not value or not value.isprintable():
            raise ValueError("Ongeldige naam")
        return value


class TopologyLink(TopologyLinkIn):
    id: str


_LIST = TypeAdapter(list[TopologyLink])


class LinkError(ValueError):
    pass


class TopologyLinkStore:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()

    def list(self) -> list[TopologyLink]:
        with self._lock:
            return self._read()

    def add(self, link: TopologyLinkIn) -> TopologyLink:
        if link.a == link.b:
            raise LinkError("Kies twee verschillende VM's")
        with self._lock:
            links = self._read()
            pair = {link.a, link.b}
            if any({x.a, x.b} == pair and x.label == link.label for x in links):
                raise LinkError("Deze verbinding bestaat al")
            if len(links) >= MAX_LINKS:
                raise LinkError(f"Maximaal {MAX_LINKS} verbindingen")
            new = TopologyLink(id=secrets.token_hex(6), **link.model_dump())
            self._write([*links, new])
            return new

    def remove(self, link_id: str) -> bool:
        with self._lock:
            links = self._read()
            kept = [x for x in links if x.id != link_id]
            if len(kept) == len(links):
                return False
            self._write(kept)
            return True

    def _read(self) -> list[TopologyLink]:
        try:
            return _LIST.validate_json(self._path.read_bytes())
        except FileNotFoundError:
            return []
        except (OSError, ValidationError, ValueError) as exc:
            # Kapot bestand: niet crashen, wel melden. Bij de volgende wijziging wordt het
            # overschreven; daarom eerst een kopie.
            log.warning("Topologie-verbindingen onleesbaar (%s); kopie gemaakt", exc)
            with contextlib.suppress(OSError):
                self._path.replace(self._path.with_suffix(".json.kapot"))
            return []

    def _write(self, links: list[TopologyLink]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps([x.model_dump() for x in links], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        replace_with_retry(tmp, self._path)
