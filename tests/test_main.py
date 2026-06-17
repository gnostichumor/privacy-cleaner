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


@pytest.fixture(autouse=True)
def _restore_main_globals() -> Generator[None, None, None]:
    """Snapshot/restore app.main's module globals so lifespan and readiness
    tests that mutate _config/_db/_scheduler can't leak into other tests."""
    import app.main as main_mod

    saved = (main_mod._config, main_mod._db, main_mod._scheduler)
    yield
    main_mod._config, main_mod._db, main_mod._scheduler = saved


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
    """/health stays a shallow liveness probe — no DB/scheduler dependency."""
    _app, client, _config = app_and_client
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz_ready_when_db_and_scheduler_ok(app_and_client: Any) -> None:
    from unittest.mock import MagicMock

    import app.main as main_mod

    _app, client, _config = app_and_client
    saved = main_mod._scheduler
    main_mod._scheduler = MagicMock(running=True)
    try:
        response = client.get("/readyz")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ready"
        assert body["checks"] == {"database": "ok", "scheduler": "ok"}
    finally:
        main_mod._scheduler = saved


def test_readyz_not_ready_when_scheduler_down(app_and_client: Any) -> None:
    import app.main as main_mod

    _app, client, _config = app_and_client
    saved = main_mod._scheduler
    main_mod._scheduler = None  # not started
    try:
        response = client.get("/readyz")
        assert response.status_code == 503
        body = response.json()
        assert body["status"] == "not_ready"
        assert body["checks"]["scheduler"] == "error"
        assert body["checks"]["database"] == "ok"
    finally:
        main_mod._scheduler = saved


def test_readyz_not_ready_when_db_unavailable() -> None:
    from unittest.mock import MagicMock

    from fastapi.testclient import TestClient

    import app.main as main_mod
    from app.main import app

    saved_db = main_mod._db
    saved_scheduler = main_mod._scheduler
    main_mod._db = None  # not connected
    main_mod._scheduler = MagicMock(running=True)
    try:
        client = TestClient(app)
        response = client.get("/readyz")
        assert response.status_code == 503
        body = response.json()
        assert body["status"] == "not_ready"
        assert body["checks"]["database"] == "error"
    finally:
        main_mod._db = saved_db
        main_mod._scheduler = saved_scheduler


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


def test_supervise_swallows_and_logs_crash(caplog: pytest.LogCaptureFixture) -> None:
    import logging

    import app.main as main_mod

    async def _boom() -> None:
        msg = "background boom"
        raise RuntimeError(msg)

    with caplog.at_level(logging.ERROR, logger=main_mod.logger.name):
        # Does NOT raise — the crash is caught and logged.
        asyncio.run(main_mod._supervise(_boom(), "worker"))

    assert any("worker" in r.getMessage() and r.exc_info for r in caplog.records)


def test_supervise_propagates_cancellation() -> None:
    import app.main as main_mod

    async def _runner() -> None:
        async def _never() -> None:
            await asyncio.Event().wait()  # blocks forever

        task = asyncio.create_task(main_mod._supervise(_never(), "worker"))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(_runner())


def test_supervise_runs_coro_to_completion() -> None:
    import app.main as main_mod

    seen: list[str] = []

    async def _ok() -> None:
        seen.append("ran")

    asyncio.run(main_mod._supervise(_ok(), "worker"))
    assert seen == ["ran"]


def test_lifespan_launches_and_stops_background_tasks() -> None:
    from unittest.mock import AsyncMock, patch

    from pydantic import SecretStr

    import app.main as main_mod
    from app.config import Address, Config, EmailConfig, OptionsConfig, ProfileConfig

    config = Config(
        profile=ProfileConfig(
            first_name="T",
            last_name="T",
            email="t@t.com",
            addresses=[Address(street="S", city="C", state="ST", zip="Z")],
        ),
        email=EmailConfig(
            smtp_host="localhost",
            imap_host="imap.example.com",
            imap_user="user",
            imap_password=SecretStr("pass"),  # pragma: allowlist secret
        ),
        options=OptionsConfig(),
    )
    mock_db = AsyncMock()

    saved_config = main_mod._config
    saved_db = main_mod._db

    try:
        with (
            patch("app.main.load_config", return_value=config),
            patch(
                "app.main.aiosqlite.connect",
                new=AsyncMock(return_value=mock_db),
            ),
            patch("app.main.init_db", new_callable=AsyncMock),
            patch("app.main.setup_logging"),
            patch("app.main.monitor_inbox", new_callable=AsyncMock) as mock_monitor,
            patch("app.main.process_confirmation_queue", new_callable=AsyncMock) as mock_queue,
            patch("app.main.start_scheduler", new_callable=AsyncMock) as mock_scheduler,
        ):
            from unittest.mock import MagicMock

            mock_scheduler.return_value = MagicMock()

            async def _run() -> None:
                async with main_mod.lifespan(main_mod.app):
                    mock_monitor.assert_called_once()
                    mock_queue.assert_called_once()

                    call_args = mock_monitor.call_args
                    assert isinstance(call_args.kwargs.get("stop_event"), asyncio.Event)

            asyncio.run(_run())

        mock_db.close.assert_called_once()
    finally:
        main_mod._config = saved_config
        main_mod._db = saved_db


def test_lifespan_uses_env_driven_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    """CONFIG_PATH / DATABASE_PATH drive the paths the lifespan loads from."""
    from unittest.mock import AsyncMock, MagicMock, patch

    import app.main as main_mod
    from app.config import Address, Config, EmailConfig, OptionsConfig, ProfileConfig

    config = Config(
        profile=ProfileConfig(
            first_name="T",
            last_name="T",
            email="t@t.com",
            addresses=[Address(street="S", city="C", state="ST", zip="Z")],
        ),
        email=EmailConfig(smtp_host="localhost"),
        options=OptionsConfig(),
    )
    monkeypatch.setenv("CONFIG_PATH", "/tmp/from-env-config.yaml")
    monkeypatch.setenv("DATABASE_PATH", "/tmp/from-env-state.db")

    saved_config = main_mod._config
    saved_db = main_mod._db
    try:
        with (
            patch("app.main.load_config", return_value=config) as mock_load,
            patch(
                "app.main.aiosqlite.connect", new=AsyncMock(return_value=AsyncMock())
            ) as mock_connect,
            patch("app.main.init_db", new_callable=AsyncMock),
            patch("app.main.setup_logging"),
            patch("app.main.monitor_inbox", new_callable=AsyncMock),
            patch("app.main.process_confirmation_queue", new_callable=AsyncMock),
            patch("app.main.start_scheduler", new_callable=AsyncMock) as mock_scheduler,
        ):
            mock_scheduler.return_value = MagicMock()

            async def _run() -> None:
                async with main_mod.lifespan(main_mod.app):
                    pass

            asyncio.run(_run())

        mock_load.assert_called_once_with("/tmp/from-env-config.yaml")
        mock_connect.assert_called_once_with("/tmp/from-env-state.db")
    finally:
        main_mod._config = saved_config
        main_mod._db = saved_db


def test_lifespan_configures_logging_from_config() -> None:
    """The lifespan wires setup_logging() with the config's level and format."""
    from unittest.mock import AsyncMock, MagicMock, patch

    import app.main as main_mod
    from app.config import Address, Config, EmailConfig, OptionsConfig, ProfileConfig

    config = Config(
        profile=ProfileConfig(
            first_name="T",
            last_name="T",
            email="t@t.com",
            addresses=[Address(street="S", city="C", state="ST", zip="Z")],
        ),
        email=EmailConfig(smtp_host="localhost"),
        options=OptionsConfig(log_level="DEBUG", log_format="json"),
    )

    saved_config = main_mod._config
    saved_db = main_mod._db
    try:
        with (
            patch("app.main.load_config", return_value=config),
            patch("app.main.aiosqlite.connect", new=AsyncMock(return_value=AsyncMock())),
            patch("app.main.init_db", new_callable=AsyncMock),
            patch("app.main.monitor_inbox", new_callable=AsyncMock),
            patch("app.main.process_confirmation_queue", new_callable=AsyncMock),
            patch("app.main.start_scheduler", new_callable=AsyncMock) as mock_scheduler,
            patch("app.main.setup_logging") as mock_setup_logging,
        ):
            mock_scheduler.return_value = MagicMock()

            async def _run() -> None:
                async with main_mod.lifespan(main_mod.app):
                    pass

            asyncio.run(_run())

        mock_setup_logging.assert_called_once_with("DEBUG", "json")
    finally:
        main_mod._config = saved_config
        main_mod._db = saved_db


def test_lifespan_starts_job_worker() -> None:
    from unittest.mock import AsyncMock, MagicMock, patch

    import app.main as main_mod
    from app.config import Address, Config, EmailConfig, OptionsConfig, ProfileConfig

    config = Config(
        profile=ProfileConfig(
            first_name="T",
            last_name="T",
            email="t@t.com",
            addresses=[Address(street="S", city="C", state="ST", zip="Z")],
        ),
        email=EmailConfig(smtp_host="localhost"),
        options=OptionsConfig(),
    )
    with (
        patch("app.main.load_config", return_value=config),
        patch("app.main.aiosqlite.connect", new=AsyncMock(return_value=AsyncMock())),
        patch("app.main.init_db", new_callable=AsyncMock),
        patch("app.main.setup_logging"),
        patch("app.main.monitor_inbox", new_callable=AsyncMock),
        patch("app.main.process_confirmation_queue", new_callable=AsyncMock),
        patch("app.main.process_job_queue", new_callable=AsyncMock) as mock_worker,
        patch("app.main.start_scheduler", new_callable=AsyncMock) as mock_sched,
    ):
        mock_sched.return_value = MagicMock()

        async def _run() -> None:
            async with main_mod.lifespan(main_mod.app):
                mock_worker.assert_called_once()

        asyncio.run(_run())
