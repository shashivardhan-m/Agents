"""PostgreSQL advisory-locked migration coordinator and startup schema verification."""

from __future__ import annotations

import logging
import sys
import time
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from app.core.config import settings
from app.core.database import to_sync_database_url

logger = logging.getLogger(__name__)

MIGRATION_ADVISORY_LOCK_ID = 8421001


def _api_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _alembic_config() -> Config:
    root = _api_root()
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    return cfg


def _sync_database_url() -> str:
    return to_sync_database_url(settings.DATABASE_URL)


def wait_for_database(max_wait_seconds: float = 60.0, interval_seconds: float = 1.0) -> None:
    """Wait until PostgreSQL accepts connections before migrating or starting services."""
    deadline = time.monotonic() + max_wait_seconds
    sync_url = _sync_database_url()
    last_err: Exception | None = None

    while time.monotonic() < deadline:
        engine = create_engine(sync_url, poolclass=NullPool)
        try:
            with engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return
        except Exception as exc:
            last_err = exc
            time.sleep(interval_seconds)
        finally:
            engine.dispose()

    raise RuntimeError(
        f"Database did not become reachable within {max_wait_seconds}s: {type(last_err).__name__}"
    )


def get_schema_status() -> dict[str, Any]:
    """Compare live DB Alembic revision against repository migration head."""
    cfg = _alembic_config()
    script = ScriptDirectory.from_config(cfg)
    head_rev = script.get_current_head()
    sync_url = _sync_database_url()

    engine = create_engine(sync_url, poolclass=NullPool)
    current_rev: str | None = None
    try:
        with engine.connect() as conn:
            context = MigrationContext.configure(conn)
            current_rev = context.get_current_revision()
    finally:
        engine.dispose()

    return {
        "current_revision": current_rev,
        "head_revision": head_rev,
        "up_to_date": bool(head_rev and current_rev == head_rev),
    }


def wait_for_schema_head(
    max_wait_seconds: float = 60.0,
    interval_seconds: float = 1.0,
) -> dict[str, Any]:
    """Block until PostgreSQL reaches the repository's Alembic head revision."""
    deadline = time.monotonic() + max_wait_seconds
    while time.monotonic() < deadline:
        try:
            status = get_schema_status()
            if status["up_to_date"]:
                return status
        except Exception:
            pass
        time.sleep(interval_seconds)

    status = get_schema_status()
    raise RuntimeError(
        f"Database schema did not reach head ({status['head_revision']}); "
        f"current={status['current_revision']}"
    )


def run_locked_migrations() -> dict[str, Any]:
    """Acquire PostgreSQL advisory lock, apply Alembic upgrade head once, and verify head."""
    wait_for_database()
    sync_url = _sync_database_url()
    cfg = _alembic_config()
    engine = create_engine(sync_url, poolclass=NullPool)

    try:
        with engine.connect() as conn:
            conn.execute(
                text("SELECT pg_advisory_lock(:lock_id)"),
                {"lock_id": MIGRATION_ADVISORY_LOCK_ID},
            )
            try:
                command.upgrade(cfg, "head")
            finally:
                conn.execute(
                    text("SELECT pg_advisory_unlock(:lock_id)"),
                    {"lock_id": MIGRATION_ADVISORY_LOCK_ID},
                )
    finally:
        engine.dispose()

    status = get_schema_status()
    if not status["up_to_date"]:
        raise RuntimeError(
            f"Migration verification failed: current={status['current_revision']} "
            f"expected={status['head_revision']}"
        )
    return status


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        status = run_locked_migrations()
        logger.info("Migrations complete at head revision: %s", status["head_revision"])
        return 0
    except Exception as exc:
        logger.error("Migration coordinator failed: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
