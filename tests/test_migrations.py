"""Tests for Alembic migrations — initial_schema."""

import sqlite3
import tempfile
from pathlib import Path

from alembic.command import downgrade, upgrade
from alembic.config import Config as AlembicConfig


def _alembic_cfg(db_url: str) -> AlembicConfig:
    """Create an Alembic config pointed at a temp SQLite database."""
    cfg = AlembicConfig("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", db_url)
    # Suppress log output during tests
    cfg.set_main_option("disable_logging", "true")
    return cfg


def test_alembic_upgrade_creates_schema() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        db_url = f"sqlite:///{db_path}"
        cfg = _alembic_cfg(db_url)

        upgrade(cfg, "head")

        # Verify tables exist
        conn = sqlite3.connect(db_path)
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        expected = {"brokers", "submissions", "confirmation_queue", "runs"}
        assert expected.issubset(tables)

        # Verify indexes exist
        indexes = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
        }
        expected_idx = {
            "idx_submissions_broker",
            "idx_submissions_status",
            "idx_confirmation_queue_status",
            "idx_runs_started",
        }
        assert expected_idx.issubset(indexes)
        conn.close()


def test_alembic_downgrade_drops_tables() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        db_url = f"sqlite:///{db_path}"
        cfg = _alembic_cfg(db_url)

        upgrade(cfg, "head")
        downgrade(cfg, "base")  # unwind the full migration chain

        conn = sqlite3.connect(db_path)
        user_tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT IN ('alembic_version', 'sqlite_sequence')"
            ).fetchall()
        }
        # All user tables should be dropped
        assert user_tables == set()
        conn.close()


def test_runs_has_error_detail_column() -> None:
    """The runs table gains an error_detail column at head."""
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        cfg = _alembic_cfg(f"sqlite:///{db_path}")
        upgrade(cfg, "head")

        conn = sqlite3.connect(db_path)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(runs)").fetchall()}
        conn.close()
        assert "error_detail" in cols


def test_alembic_round_trip() -> None:
    """Upgrade → downgrade → upgrade should succeed without errors."""
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        db_url = f"sqlite:///{db_path}"
        cfg = _alembic_cfg(db_url)

        upgrade(cfg, "head")
        downgrade(cfg, "-1")
        upgrade(cfg, "head")  # No exception = pass

        conn = sqlite3.connect(db_path)
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        assert "brokers" in tables
        assert "submissions" in tables
        conn.close()


def test_jobs_table_created_at_head() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        cfg = _alembic_cfg(f"sqlite:///{db_path}")
        upgrade(cfg, "head")

        conn = sqlite3.connect(db_path)
        tables = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)").fetchall()}
        conn.close()
        assert "jobs" in tables
        assert {"id", "broker_id", "method", "status", "submission_id"}.issubset(cols)


def test_jobs_run_id_column_at_head() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        cfg = _alembic_cfg(f"sqlite:///{db_path}")
        upgrade(cfg, "head")
        conn = sqlite3.connect(db_path)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(jobs)").fetchall()}
        conn.close()
        assert "run_id" in cols


def test_submissions_sent_content_column_at_head() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = str(Path(tmp) / "test.db")
        cfg = _alembic_cfg(f"sqlite:///{db_path}")
        upgrade(cfg, "head")
        conn = sqlite3.connect(db_path)
        cols = {r[1] for r in conn.execute("PRAGMA table_info(submissions)").fetchall()}
        conn.close()
        assert "sent_content" in cols
