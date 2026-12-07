"""Zelf getekende verbindingen in de topologie."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.hypervisor.fake_backend import FakeBackend
from app.main import create_app

from .conftest import TOKEN


@pytest.fixture
def topo(tmp_path: Path) -> TestClient:
    settings = Settings(hypervisor="fake", api_token=TOKEN, app_data_dir=tmp_path)
    with TestClient(
        create_app(settings, backend=FakeBackend()),
        headers={"Authorization": f"Bearer {TOKEN}"},
    ) as c:
        yield c


def test_add_list_delete(topo: TestClient, tmp_path: Path) -> None:
    assert topo.get("/api/topology/links").json() == []
    made = topo.post("/api/topology/links", json={"a": "FAKEPFSENSE01", "b": "FAKEKALI00001"})
    assert made.status_code == 201
    link = made.json()
    assert link["label"] == "Tailscale" and len(link["id"]) == 12
    assert (tmp_path / "topology-links.json").is_file()
    assert topo.get("/api/topology/links").json() == [link]

    assert topo.delete(f"/api/topology/links/{link['id']}").status_code == 204
    assert topo.get("/api/topology/links").json() == []
    assert topo.delete(f"/api/topology/links/{link['id']}").status_code == 404


def test_validation(topo: TestClient) -> None:
    same = {"a": "FAKEPFSENSE01", "b": "FAKEPFSENSE01"}
    assert topo.post("/api/topology/links", json=same).status_code == 409
    bad_id = {"a": "../x", "b": "FAKEKALI00001"}
    assert topo.post("/api/topology/links", json=bad_id).status_code == 422
    long = {"a": "FAKEPFSENSE01", "b": "FAKEKALI00001", "label": "x" * 41}
    assert topo.post("/api/topology/links", json=long).status_code == 422
    ok = {"a": "FAKEPFSENSE01", "b": "FAKEKALI00001", "label": "WireGuard"}
    assert topo.post("/api/topology/links", json=ok).status_code == 201
    dup = {"a": "FAKEKALI00001", "b": "FAKEPFSENSE01", "label": "WireGuard"}
    assert topo.post("/api/topology/links", json=dup).status_code == 409
    assert topo.delete("/api/topology/links/..%2Fx").status_code in (404, 422)
    assert topo.get("/api/topology/links", headers={"Authorization": ""}).status_code == 401


def test_broken_file_is_set_aside(topo: TestClient, tmp_path: Path) -> None:
    (tmp_path / "topology-links.json").write_text("{kapot", encoding="utf-8")
    assert topo.get("/api/topology/links").json() == []
    assert (tmp_path / "topology-links.json.kapot").is_file()
