"""Tests for scripts/import_brokers.py."""

import asyncio
import tempfile
from pathlib import Path

import aiosqlite
import pytest
import yaml


def _write_brokers_yaml(brokers: list[dict[str, str]], dirpath: str) -> Path:
    target = Path(dirpath) / "brokers.yaml"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(yaml.dump({"brokers": brokers}))
    return target


def test_import_valid_brokers_yaml() -> None:
    brokers = [
        {"name": "TestEmail1", "method": "email", "email": "test1@example.com"},
        {"name": "TestEmail2", "method": "email", "email": "test2@example.com"},
        {"name": "TestForm1", "method": "form", "opt_out_url": "https://example.com/optout"},
    ]

    async def _run() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            yaml_path = _write_brokers_yaml(brokers, tmp)
            db_path = str(Path(tmp) / "state.db")

            import importlib

            import scripts.import_brokers

            importlib.reload(scripts.import_brokers)
            await scripts.import_brokers.main(yaml_path=str(yaml_path), db_path=db_path)

            conn = await aiosqlite.connect(db_path)
            cursor = await conn.execute("SELECT COUNT(*) FROM brokers")
            row = await cursor.fetchone()
            count = tuple(row)[0] if row else 0
            assert count == 3

            cursor = await conn.execute("SELECT name, method FROM brokers ORDER BY name")
            rows = await cursor.fetchall()
            names = [(r[0], r[1]) for r in rows]
            assert ("TestEmail1", "email") in names
            assert ("TestForm1", "form") in names
            await conn.close()

    asyncio.run(_run())


def test_empty_brokers_yaml_prints_message(capsys: pytest.CaptureFixture[str]) -> None:
    async def _run() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            yaml_path = _write_brokers_yaml([], tmp)
            db_path = str(Path(tmp) / "state.db")

            import importlib

            import scripts.import_brokers

            importlib.reload(scripts.import_brokers)
            await scripts.import_brokers.main(yaml_path=str(yaml_path), db_path=db_path)

    asyncio.run(_run())

    captured = capsys.readouterr()
    assert "No brokers defined" in captured.out


def test_missing_brokers_yaml_exits(capsys: pytest.CaptureFixture[str]) -> None:
    import importlib

    import scripts.import_brokers

    importlib.reload(scripts.import_brokers)

    async def _run() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "state.db")
            with pytest.raises(SystemExit):
                await scripts.import_brokers.main(
                    yaml_path=str(Path(tmp) / "nonexistent.yaml"),
                    db_path=db_path,
                )

    asyncio.run(_run())

    captured = capsys.readouterr()
    assert "not found" in captured.out


def test_malformed_entry_skipped() -> None:
    """Entry missing 'name' field should be skipped; valid entries still imported."""
    brokers = [
        {"method": "email", "email": "test@example.com"},  # Missing 'name'
        {"name": "GoodBroker", "method": "email", "email": "good@example.com"},
    ]

    async def _run() -> None:
        with tempfile.TemporaryDirectory() as tmp:
            yaml_path = _write_brokers_yaml(brokers, tmp)
            db_path = str(Path(tmp) / "state.db")

            import importlib

            import scripts.import_brokers

            importlib.reload(scripts.import_brokers)
            await scripts.import_brokers.main(yaml_path=str(yaml_path), db_path=db_path)

            conn = await aiosqlite.connect(db_path)
            cursor = await conn.execute("SELECT COUNT(*) FROM brokers")
            row = await cursor.fetchone()
            count = tuple(row)[0] if row else 0
            assert count == 1  # Only GoodBroker
            await conn.close()

    asyncio.run(_run())
