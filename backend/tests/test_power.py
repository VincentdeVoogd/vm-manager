from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.hypervisor.base import ActionNotAllowed
from app.models import PowerAction, PowerState
from app.services.power import ALLOWED, check_transition


@pytest.mark.parametrize("action", list(PowerAction))
def test_every_action_has_rules(action: PowerAction) -> None:
    assert ALLOWED[action]


@pytest.mark.parametrize(
    ("state", "action", "ok"),
    [
        (PowerState.OFF, PowerAction.START, True),
        (PowerState.SUSPENDED, PowerAction.START, True),
        (PowerState.ON, PowerAction.START, False),
        (PowerState.OFF, PowerAction.SHUTDOWN, False),
        (PowerState.PAUSED, PowerAction.POWER_OFF, True),
        (PowerState.PAUSED, PowerAction.RESUME, True),
        (PowerState.ON, PowerAction.RESUME, False),
        (PowerState.OFF, PowerAction.PAUSE, False),
        (PowerState.UNKNOWN, PowerAction.START, True),  # VMware beslist
    ],
)
def test_transitions(state: PowerState, action: PowerAction, ok: bool) -> None:
    if ok:
        check_transition(state, action)
    else:
        with pytest.raises(ActionNotAllowed):
            check_transition(state, action)


# ---------- API (FakeBackend) ----------

WIN = "FAKEWIN110001"  # staat uit
KALI = "FAKEKALI00001"  # staat aan


def test_start_and_stop_via_api(client: TestClient) -> None:
    r = client.post(f"/api/vms/{WIN}/power", json={"action": "start"})
    assert r.status_code == 200 and r.json()["power_state"] == "on"
    assert client.get(f"/api/vms/{WIN}").json()["power_state"] == "on"

    r = client.post(f"/api/vms/{WIN}/power", json={"action": "poweroff"})
    assert r.json()["power_state"] == "off"


def test_pause_resume_cycle(client: TestClient) -> None:
    for action, expected in [("pause", "paused"), ("resume", "on"), ("suspend", "suspended")]:
        r = client.post(f"/api/vms/{KALI}/power", json={"action": action})
        assert r.json()["power_state"] == expected


def test_invalid_transition_gives_409(client: TestClient) -> None:
    r = client.post(f"/api/vms/{KALI}/power", json={"action": "start"})
    assert r.status_code == 409
    assert r.json()["code"] == "action_not_allowed"
    assert "staat aan" in r.json()["detail"]


def test_power_validation_and_auth(client: TestClient) -> None:
    assert client.post(f"/api/vms/{KALI}/power", json={"action": "reboot"}).status_code == 422
    assert client.post(f"/api/vms/{KALI}/power", json={}).status_code == 422
    assert client.post("/api/vms/BESTAATNIET/power", json={"action": "pause"}).status_code == 404
    r = client.post(
        f"/api/vms/{KALI}/power", json={"action": "pause"}, headers={"Authorization": ""}
    )
    assert r.status_code == 401
