"""Tests for app.main — FastAPI app with lifespan."""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient


def _write_config(data: dict[str, Any], dirpath: str) -> str:
    """Write a config dict as YAML to dirpath/config.yaml."""
    target = Path(dirpath) / "config.yaml"
    target.write_text(yaml.dump(data))
    return str(target)


@pytest.fixture()
def app_and_client() -> Generator[tuple[Any, Any, Any], None, None]:
    """Create a FastAPI app with a temp config and in-memory sqlite DB."""
    import aiosqlite

    from app.config import load_config
    from app.db import init_db
    from app.main import app

    with tempfile.TemporaryDirectory() as tmp:
        config_data = {
            "profile": {
                "first_name": "Test",
                "last_name": "User",
                "email": "test@example.com",
                "addresses": [
                    {"street": "123 Main", "city": "TestCity", "state": "TS", "zip": "12345"}
                ],
            },
            "email": {"smtp_host": "smtp.example.com"},
        }
        config_path = _write_config(config_data, tmp)
        config = load_config(config_path)

        import app.main as main_mod

        saved_config = main_mod._config
        saved_db = main_mod._db

        async def _setup() -> None:
            main_mod._config = config
            main_mod._db = await aiosqlite.connect(":memory:")
            await init_db(main_mod._db)

        asyncio.run(_setup())

        client = TestClient(app)
        yield app, client, config

        async def _teardown() -> None:
            if main_mod._db:
                await main_mod._db.close()

        asyncio.run(_teardown())
        main_mod._config = saved_config
        main_mod._db = saved_db


def test_health_endpoint_returns_ok(app_and_client: Any) -> None:
    _app, client, _config = app_and_client
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_get_config_returns_config(app_and_client: Any) -> None:
    _app, _client, config = app_and_client
    import app.main as main_mod

    assert main_mod._config is not None
    assert main_mod._config.profile.first_name == "Test"
    assert main_mod._config.profile.email == "test@example.com"


def test_get_config_raises_when_not_loaded() -> None:
    import app.main as main_mod

    saved = main_mod._config
    main_mod._config = None
    try:
        with pytest.raises(RuntimeError, match="Config not loaded"):
            asyncio.run(main_mod.get_config())
    finally:
        main_mod._config = saved


def test_app_mounts_router(app_and_client: Any) -> None:
    _app, client, _config = app_and_client
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_unknown_path_returns_404(app_and_client: Any) -> None:
    _app, client, _config = app_and_client
    response = client.get("/nonexistent")
    assert response.status_code == 404
