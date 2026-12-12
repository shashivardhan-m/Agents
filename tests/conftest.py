"""Shared integration and security test fixtures using real PostgreSQL and FastAPI."""

from __future__ import annotations

import os
import socket
import sys
import threading
import time
from pathlib import Path
from typing import AsyncGenerator, Generator

import httpx
import pytest
import pytest_asyncio
import uvicorn
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

REPO_ROOT = Path(__file__).resolve().parents[1]
API_DIR = REPO_ROOT / "apps" / "api"
SDK_DIR = REPO_ROOT / "packages" / "python-sdk"

for p in (str(API_DIR), str(SDK_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://arp_user:arp_password@localhost:5432/arp_test_db",
)
os.environ.setdefault(
    "SECRET_KEY",
    "test-integration-secret-key-at-least-32-characters-long",
)

DATABASE_URL = os.environ["DATABASE_URL"]


def _ensure_isolated_test_database() -> None:
    """Create and migrate the isolated integration test database if needed."""
    from urllib.parse import urlparse

    import psycopg2

    parsed = urlparse(DATABASE_URL.replace("+asyncpg", ""))
    target_db = (parsed.path or "/arp_test_db").lstrip("/")
    if not target_db:
        return
    admin_conn = psycopg2.connect(
        host=parsed.hostname or "localhost",
        port=parsed.port or 5432,
        user=parsed.username or "arp_user",
        password=parsed.password or "arp_password",
        dbname="postgres",
    )
    admin_conn.autocommit = True
    try:
        with admin_conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (target_db,))
            if cur.fetchone() is None:
                cur.execute(f'CREATE DATABASE "{target_db}"')
    finally:
        admin_conn.close()

    from app.core.migrate import run_locked_migrations

    run_locked_migrations()


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="session")
def live_api_url() -> Generator[str, None, None]:
    """Start the real FastAPI app on an ephemeral port using uvicorn."""
    _ensure_isolated_test_database()
    from app.main import app

    port = _find_free_port()
    config = uvicorn.Config(
        app=app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        workers=1,
        proxy_headers=False,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline:
        try:
            resp = httpx.get(f"{base_url}/api/v1/system/health", timeout=1.0)
            if resp.status_code == 200:
                break
        except Exception:
            time.sleep(0.1)
    else:
        server.should_exit = True
        raise RuntimeError("Uvicorn server failed to become healthy within 15s")

    yield base_url

    server.should_exit = True
    thread.join(timeout=5.0)


@pytest_asyncio.fixture
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    """Provide an independent AsyncSession connected to real PostgreSQL."""
    engine = create_async_engine(DATABASE_URL, poolclass=NullPool)
    session_factory = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        yield session
    await engine.dispose()


@pytest_asyncio.fixture(autouse=True)
async def clean_database() -> AsyncGenerator[None, None]:
    """Ensure clean PostgreSQL state before and after each test."""
    engine = create_async_engine(DATABASE_URL, poolclass=NullPool)

    async def _truncate() -> None:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "TRUNCATE TABLE job_attempts, outbox_events, background_jobs, "
                    "trace_processing_summaries, project_operational_summaries, "
                    "user_sessions, audit_logs, events, spans, traces, api_keys, "
                    "projects, organization_memberships, organizations, users CASCADE"
                )
            )

    async def _reset_redis() -> None:
        from app.core.redis_client import get_sync_redis, reset_redis_clients

        reset_redis_clients()
        try:
            r = get_sync_redis()
            for pattern in ("arp:rl:*", "arp:revoked_sid:*"):
                keys = list(r.scan_iter(match=pattern, count=500))
                if keys:
                    r.delete(*keys)
        except Exception:
            pass
        reset_redis_clients()

    await _truncate()
    await _reset_redis()
    try:
        yield
    finally:
        await _reset_redis()
        await _truncate()
        await engine.dispose()
