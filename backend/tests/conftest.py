from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.hypervisor.fake_backend import FakeBackend
from app.main import create_app

pytest_plugins = ["tests.vmware_fixtures"]

FIXTURES = Path(__file__).parent / "fixtures"
TOKEN = "test-token-123"


@pytest.fixture
def fixtures() -> Path:
    return FIXTURES


@pytest.fixture
def settings() -> Settings:
    return Settings(hypervisor="fake", api_token=TOKEN)


@pytest.fixture
def client(settings: Settings) -> TestClient:
    app = create_app(settings, backend=FakeBackend())
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as c:
        yield c
