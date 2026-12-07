"""Welke power-actie mag in welke toestand? Gedeeld door alle backends.

Zo krijg je een duidelijke 409 ("VM staat al aan") i.p.v. een cryptische fout van VMware.
"""

from __future__ import annotations

from app.hypervisor.base import ActionNotAllowed
from app.models import PowerAction, PowerState

ALLOWED: dict[PowerAction, set[PowerState]] = {
    PowerAction.START: {PowerState.OFF, PowerState.SUSPENDED},
    PowerAction.SHUTDOWN: {PowerState.ON},
    PowerAction.POWER_OFF: {PowerState.ON, PowerState.PAUSED, PowerState.SUSPENDED},
    PowerAction.SUSPEND: {PowerState.ON},
    PowerAction.PAUSE: {PowerState.ON},
    PowerAction.RESUME: {PowerState.PAUSED},
}

_STATE_NL = {
    PowerState.ON: "staat aan",
    PowerState.OFF: "staat uit",
    PowerState.SUSPENDED: "is gesuspend",
    PowerState.PAUSED: "is gepauzeerd",
}


def check_transition(state: PowerState, action: PowerAction) -> None:
    """Gooit ActionNotAllowed als de actie niet kan. Bij UNKNOWN laten we VMware beslissen."""
    if state == PowerState.UNKNOWN or state in ALLOWED[action]:
        return
    raise ActionNotAllowed(f"'{action.value}' kan niet: de VM {_STATE_NL.get(state, state)}")


def state_after(action: PowerAction) -> PowerState:
    """Verwachte toestand na een geslaagde actie (handig voor de FakeBackend)."""
    return {
        PowerAction.START: PowerState.ON,
        PowerAction.SHUTDOWN: PowerState.OFF,
        PowerAction.POWER_OFF: PowerState.OFF,
        PowerAction.SUSPEND: PowerState.SUSPENDED,
        PowerAction.PAUSE: PowerState.PAUSED,
        PowerAction.RESUME: PowerState.ON,
    }[action]
