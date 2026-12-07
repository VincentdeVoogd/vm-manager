"""Openen in de webbrowser: eenmalige code -> token, en de frontend serveren."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.hypervisor.fake_backend import FakeBackend
from app.main import create_app

from .conftest import TOKEN

ORIGIN = "http://127.0.0.1:51234"


@pytest.fixture
def web_dir(tmp_path: Path) -> Path:
    (tmp_path / "index.html").write_text("<!doctype html><title>VM Manager</title>", "utf-8")
    (tmp_path / "_app").mkdir()
    (tmp_path / "_app" / "app.js").write_text("console.log(1)", "utf-8")
    return tmp_path


@pytest.fixture
def opened() -> list[str]:
    return []


@pytest.fixture
def web_client(web_dir: Path, opened: list[str]) -> TestClient:
    settings = Settings(
        hypervisor="fake", api_token=TOKEN, static_dir=web_dir, public_origin=ORIGIN
    )
    app = create_app(settings, backend=FakeBackend(), open_url=opened.append)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as c:
        yield c


def _code(url: str) -> str:
    assert url.startswith(f"{ORIGIN}/#login=")
    return url.split("#login=", 1)[1]


def test_open_gives_one_time_code_in_fragment(web_client: TestClient, opened: list[str]) -> None:
    assert web_client.post("/api/browser/open").status_code == 204
    code = _code(opened[0])
    assert TOKEN not in opened[0]  # het token zelf staat nooit in de URL

    first = web_client.post(
        "/auth/browser-login", json={"code": code}, headers={"Authorization": ""}
    )
    assert first.status_code == 200
    assert first.json() == {"token": TOKEN}
    # Eenmalig: dezelfde code werkt geen tweede keer.
    again = web_client.post(
        "/auth/browser-login", json={"code": code}, headers={"Authorization": ""}
    )
    assert again.status_code == 401


def test_wrong_code_and_open_without_token(web_client: TestClient, opened: list[str]) -> None:
    bad = web_client.post(
        "/auth/browser-login", json={"code": "x" * 43}, headers={"Authorization": ""}
    )
    assert bad.status_code == 401
    assert web_client.post("/api/browser/open", headers={"Authorization": ""}).status_code == 401
    assert opened == []


def test_open_unavailable_without_static_dir(client: TestClient) -> None:
    assert client.post("/api/browser/open").status_code == 409


def test_serves_spa_with_fallback(web_client: TestClient) -> None:
    index = web_client.get("/", headers={"Authorization": ""})
    assert index.status_code == 200 and "VM Manager" in index.text
    assert index.headers["x-frame-options"] == "DENY"
    assert index.headers["cache-control"] == "no-cache"
    # Een route van de SPA bestaat niet als bestand: index.html terug.
    deep = web_client.get("/machines/ABC", headers={"Authorization": ""})
    assert deep.status_code == 200 and "VM Manager" in deep.text
    assert web_client.get("/_app/app.js").text == "console.log(1)"
    # API blijft API (geen index.html als fallback), en zonder token geweigerd.
    assert web_client.get("/api/bestaat-niet").status_code == 404
    assert web_client.get("/api/vms", headers={"Authorization": ""}).status_code == 401
    assert web_client.get("/health").json() == {"status": "ok"}


def test_no_path_traversal(web_client: TestClient, web_dir: Path) -> None:
    (web_dir.parent / "geheim.txt").write_text("geheim", "utf-8")
    for path in ("/../geheim.txt", "/%2e%2e/geheim.txt", "/_app/..%5C..%5Cgeheim.txt"):
        assert "geheim" not in web_client.get(path).text


def test_websocket_origin_includes_own_origin(web_client: TestClient) -> None:
    assert ORIGIN in web_client.app.state.ws_allowed_origins


def test_public_origin_only_loopback() -> None:
    with pytest.raises(ValueError):
        Settings(public_origin="http://0.0.0.0:8000")


def test_open_specific_page(web_client: TestClient, opened: list[str]) -> None:
    assert web_client.post("/api/browser/open", json={"path": "/machines/ABC"}).status_code == 204
    assert opened[0].startswith(f"{ORIGIN}/machines/ABC#login=")
    # Geen andere sites of rare paden.
    for bad in ("//evil.example", "https://evil.example", "/../x", "/a?b=c", "machines"):
        assert web_client.post("/api/browser/open", json={"path": bad}).status_code == 422
    assert len(opened) == 1
