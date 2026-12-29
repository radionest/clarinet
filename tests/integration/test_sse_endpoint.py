"""Endpoint tests for GET /api/events (SSE stream).

The stream is a plain HTTP GET, so it behaves like any other authenticated
endpoint: no cookie -> 401 before the handler runs (covered over HTTP). The
handler's response construction is tested by calling it directly — iterating
the body over httpx's ASGI transport would block on the long-lived generator,
so the generator's internal loop (ping/revalidate/queue) is verified manually
in Phase 3 and by the bus unit tests, not here.
"""

import asyncio
import contextlib
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from fastapi import FastAPI, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from starlette.requests import Request

from clarinet.api.routers import sse as sse_mod
from clarinet.api.routers.sse import events_stream
from clarinet.models.auth import AccessToken
from clarinet.models.user import UserRolesLink, UserRole
from clarinet.services.events import bus as bus_mod
from clarinet.settings import settings
from clarinet.utils.db_manager import db_manager
from tests.utils.asgi_probe import Stream, use_pool
from tests.utils.factories import make_user
from tests.utils.urls import SSE_URL


def _request() -> Request:
    return Request(
        {"type": "http", "method": "GET", "path": SSE_URL, "headers": [], "query_string": b""}
    )


@pytest.mark.asyncio
async def test_sse_rejects_without_cookie(unauthenticated_client):
    resp = await unauthenticated_client.get(SSE_URL)
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_sse_handshake_builds_event_stream(test_session, monkeypatch):
    @contextlib.asynccontextmanager
    async def fake_session_ctx():
        yield test_session

    # _load_allowed_types opens a short-lived session via db_manager; point it
    # at the test session (no query runs for a superuser with no roles).
    monkeypatch.setattr(db_manager, "get_async_session_context", fake_session_ctx)
    bus_mod.set_event_bus(bus_mod.EventBus(asyncio.get_running_loop()))
    try:
        resp = await events_stream(_request(), make_user(is_superuser=True))
        assert resp.status_code == 200
        assert resp.media_type == "text/event-stream"
        assert resp.headers["x-accel-buffering"] == "no"
    finally:
        bus_mod.set_event_bus(None)


@pytest.mark.asyncio
async def test_sse_unavailable_without_bus(monkeypatch):
    bus_mod.set_event_bus(None)
    with pytest.raises(HTTPException) as exc:
        await events_stream(_request(), make_user(is_superuser=True))
    assert exc.value.status_code == 503


FIRST_FRAME = b"retry: 3000\n\n"
TOKEN = "sse-pool-token"


async def seed_session(engine) -> str:
    """Persist a superuser holding a role, with a live cookie token, on ``engine``.

    The role makes ``_load_allowed_types`` run its RBAC query, so the handler
    needs a second pooled connection the way it does for every real user.
    """
    user = make_user(is_superuser=True)
    now = datetime.now(UTC)
    factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with factory() as session:
        session.add(user)
        await session.flush()
        session.add(UserRole(name="sse-viewer"))
        session.add(UserRolesLink(user_id=user.id, role_name="sse-viewer"))
        session.add(
            AccessToken(token=TOKEN, user_id=user.id, expires_at=now + timedelta(hours=1), last_accessed=now)
        )
        await session.commit()
    return TOKEN


def sse_app() -> FastAPI:
    """The real SSE router on the real auth chain — no dependency overrides."""
    app = FastAPI()
    app.include_router(sse_mod.router, prefix="/api")
    return app


@pytest_asyncio.fixture
async def live_bus():
    bus = bus_mod.EventBus(asyncio.get_running_loop())
    bus_mod.set_event_bus(bus)
    yield bus
    bus_mod.set_event_bus(None)


@pytest.mark.asyncio
async def test_open_stream_holds_no_pooled_connection(tmp_path, monkeypatch, live_bus):
    engine = await use_pool(tmp_path, monkeypatch, size=5)
    stream = Stream(sse_app(), SSE_URL, await seed_session(engine))
    try:
        assert await stream.read() == FIRST_FRAME
        assert stream.status == 200
        assert engine.pool.checkedout() == 0
        assert await stream.disconnect() is None
    finally:
        await stream.disconnect()
        await engine.dispose()


@pytest.mark.asyncio
async def test_open_stream_does_not_starve_the_next_one(tmp_path, monkeypatch, live_bus):
    engine = await use_pool(tmp_path, monkeypatch, size=2, timeout=1.0)
    token = await seed_session(engine)
    first = Stream(sse_app(), SSE_URL, token)
    try:
        assert await first.read() == FIRST_FRAME
        second = Stream(sse_app(), SSE_URL, token)
        try:
            chunk = await second.read()
            assert chunk == FIRST_FRAME, f"status={second.status} error={second.error}"
            assert engine.pool.checkedout() == 0
        finally:
            await second.disconnect()
    finally:
        await first.disconnect()
        await engine.dispose()
