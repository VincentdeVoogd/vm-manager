from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from app.hypervisor.base import HypervisorUnavailable
from app.hypervisor.vmware.vmrun import Vmrun, VmrunError, normalize_path

EXE = Path(r"C:\VMware\vmrun.exe")
VMX = Path(r"C:\VMs\Kali & co\Kali.vmx")  # '&' mag nooit als shell-teken werken


def _done(stdout: str = "", code: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=[], returncode=code, stdout=stdout, stderr="")


async def test_start_uses_argument_list_without_shell() -> None:
    with patch("subprocess.run", return_value=_done()) as run:
        await Vmrun(EXE).start(VMX, gui=False)
    args, kwargs = run.call_args
    assert args[0] == [str(EXE), "-T", "ws", "start", str(VMX), "nogui"]
    assert kwargs.get("shell", False) is False
    assert kwargs["timeout"] == 120.0


@pytest.mark.parametrize(
    ("call", "expected"),
    [
        (lambda v: v.start(VMX, gui=True), ["start", str(VMX), "gui"]),
        (lambda v: v.stop(VMX, hard=False), ["stop", str(VMX), "soft"]),
        (lambda v: v.stop(VMX, hard=True), ["stop", str(VMX), "hard"]),
        (lambda v: v.suspend(VMX), ["suspend", str(VMX)]),
        (lambda v: v.pause(VMX), ["pause", str(VMX)]),
        (lambda v: v.unpause(VMX), ["unpause", str(VMX)]),
    ],
)
async def test_commands(call, expected) -> None:
    with patch("subprocess.run", return_value=_done()) as run:
        await call(Vmrun(EXE))
    assert run.call_args[0][0][3:] == expected


async def test_list_running() -> None:
    out = "Total running VMs: 2\nC:\\VMs\\A\\A.vmx\nc:\\vms\\b\\B.VMX\n"
    with patch("subprocess.run", return_value=_done(out)):
        running = await Vmrun(EXE).list_running()
    assert running == {normalize_path(r"C:\VMs\A\A.vmx"), normalize_path(r"C:\vms\b\B.vmx")}
    assert normalize_path(r"c:\VMS\a\a.VMX") in running  # hoofdletterongevoelig


async def test_error_message_from_vmrun() -> None:
    out = "Error: Cannot open VM: C:\\nope\\x.vmx, The virtual machine cannot be found\n"
    with (
        patch("subprocess.run", return_value=_done(out, code=127)),
        pytest.raises(VmrunError, match=r"^Cannot open VM"),
    ):
        await Vmrun(EXE).pause(VMX)


async def test_missing_exe_and_timeout() -> None:
    with (
        patch("subprocess.run", side_effect=FileNotFoundError),
        pytest.raises(HypervisorUnavailable),
    ):
        await Vmrun(EXE).list_running()
    with (
        patch("subprocess.run", side_effect=subprocess.TimeoutExpired("vmrun", 5)),
        pytest.raises(VmrunError, match="langer dan"),
    ):
        await Vmrun(EXE, timeout=5).start(VMX, gui=False)
