"""Bewaarbeleid van .vmx-backups: per VM de laatste BACKUPS_TO_KEEP, oudere weg."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

from app.hypervisor.vmware.vmx import BACKUPS_TO_KEEP, prune_backups, write_vmx_keys

START = datetime(2026, 12, 7, 12, 0, 0)


def _backups(vmx: Path) -> list[str]:
    return sorted(p.name.removeprefix(f"{vmx.name}.") for p in vmx.parent.glob("*.vmm-backup-*"))


def test_keeps_only_the_newest(tmp_path: Path) -> None:
    vmx = tmp_path / "kali.vmx"
    vmx.write_text('displayName = "Kali"\n', encoding="utf-8")
    for i in range(BACKUPS_TO_KEEP + 3):
        write_vmx_keys(vmx, {"memsize": str(1024 + i)}, now=START + timedelta(minutes=i))

    kept = _backups(vmx)
    assert len(kept) == BACKUPS_TO_KEEP
    # De oudste drie (12:00, 12:01, 12:02) zijn weg, de nieuwste staat er nog.
    assert kept[0] == "vmm-backup-20261207-120300"
    assert kept[-1] == "vmm-backup-20261207-120700"
    # De laatste backup is de toestand vlak vóór de laatste wijziging.
    newest = tmp_path / "kali.vmx.vmm-backup-20261207-120700"
    assert 'memsize = "1030"' in newest.read_text(encoding="utf-8")


def test_same_second_counter_sorts_numerically(tmp_path: Path) -> None:
    vmx = tmp_path / "a.vmx"
    vmx.write_text("", encoding="utf-8")
    for n in (0, 2, 10):  # "-10" is nieuwer dan "-2", ook al komt het alfabetisch eerder
        suffix = f"-{n}" if n else ""
        (tmp_path / f"a.vmx.vmm-backup-20261207-120000{suffix}").write_text("")
    removed = prune_backups(vmx, keep=1)
    assert [p.name for p in removed] == [
        "a.vmx.vmm-backup-20261207-120000",
        "a.vmx.vmm-backup-20261207-120000-2",
    ]
    assert _backups(vmx) == ["vmm-backup-20261207-120000-10"]


def test_never_touches_other_files(tmp_path: Path) -> None:
    vmx = tmp_path / "a.vmx"
    vmx.write_text("", encoding="utf-8")
    others = [
        "a.vmx.vmm-backup-experiment",  # met de hand gemaakt
        "b.vmx.vmm-backup-20261207-120000",  # andere VM in dezelfde map
        "a.vmx.vmm-backup-20261207-120000.txt",
        "a.vmdk",
    ]
    for name in others:
        (tmp_path / name).write_text("")
    (tmp_path / "a.vmx.vmm-backup-20261207-110000").write_text("")
    (tmp_path / "a.vmx.vmm-backup-20261207-120000").write_text("")

    prune_backups(vmx, keep=1)

    for name in others:
        assert (tmp_path / name).exists(), name
    assert not (tmp_path / "a.vmx.vmm-backup-20261207-110000").exists()
    assert (tmp_path / "a.vmx.vmm-backup-20261207-120000").exists()


def test_failed_write_does_not_prune(tmp_path: Path) -> None:
    vmx = tmp_path / "a.vmx"
    vmx.write_text("", encoding="utf-8")
    for i in range(BACKUPS_TO_KEEP):
        (tmp_path / f"a.vmx.vmm-backup-20261207-1{i}0000").write_text("")
    with patch("os.replace", side_effect=OSError("schijf vol")), pytest.raises(OSError):
        write_vmx_keys(vmx, {"memsize": "2048"}, now=START)
    # Niets opgeruimd: de oude backups blijven (plus de nieuwe van deze poging).
    assert len(_backups(vmx)) == BACKUPS_TO_KEEP + 1


def test_prune_problem_is_not_fatal(tmp_path: Path) -> None:
    vmx = tmp_path / "a.vmx"
    vmx.write_text("", encoding="utf-8")
    for i in range(BACKUPS_TO_KEEP + 1):
        (tmp_path / f"a.vmx.vmm-backup-20261207-1{i}0000").write_text("")
    with patch.object(Path, "unlink", side_effect=PermissionError("in gebruik")):
        write_vmx_keys(vmx, {"memsize": "2048"}, now=START.replace(hour=20))
    assert 'memsize = "2048"' in vmx.read_text(encoding="utf-8")  # wijziging gelukt


def test_replace_retries_while_file_is_briefly_locked(tmp_path, monkeypatch) -> None:
    # Windows: een virusscanner houdt het bestand heel even vast -> eerst PermissionError.
    import os

    from app.hypervisor.vmware import vmx as vmx_module

    src, dst = tmp_path / "nieuw.tmp", tmp_path / "vm.vmx"
    src.write_text("nieuw", "utf-8")
    dst.write_text("oud", "utf-8")
    real_replace, failures = os.replace, [PermissionError("bezet"), PermissionError("bezet")]

    def flaky(a, b):
        if failures:
            raise failures.pop()
        real_replace(a, b)

    monkeypatch.setattr(vmx_module.os, "replace", flaky)
    vmx_module.replace_with_retry(src, dst, delay=0)
    assert dst.read_text("utf-8") == "nieuw"


def test_replace_gives_up_after_attempts(tmp_path, monkeypatch) -> None:
    import pytest

    from app.hypervisor.vmware import vmx as vmx_module

    def always(a, b):
        raise PermissionError("bezet")

    monkeypatch.setattr(vmx_module.os, "replace", always)
    with pytest.raises(PermissionError):
        vmx_module.replace_with_retry(tmp_path / "a", tmp_path / "b.vmx", attempts=3, delay=0)
