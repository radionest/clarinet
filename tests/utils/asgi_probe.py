"""Drive the ASGI app by hand where the suite's HTTP clients cannot.

The ``client`` fixtures override ``get_async_session`` and the default engine is an
in-memory ``StaticPool`` without ``checkedout()``, so neither can observe a connection
held by a request; httpx2's ``ASGITransport`` awaits the whole app and never returns from
an endless stream; ``TestClient`` is sync-only and runs the app in another event loop.
``use_pool`` and ``Stream`` fill that gap: a dedicated engine with a real pool, and one
in-flight request driven the way an ASGI server drives it.
"""

import asyncio

from fastapi import FastAPI
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlmodel import SQLModel

from clarinet.settings import settings
from clarinet.utils.db_manager import db_manager


async def use_pool(tmp_path, monkeypatch, *, size: int, pool_timeout: float = 30.0) -> AsyncEngine:
    """Point ``db_manager`` at a file-backed SQLite engine with a real pool and the schema."""
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'probe.db'}",
        pool_size=size,
        max_overflow=0,
        pool_timeout=pool_timeout,
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _foreign_keys_on(dbapi_conn, _record):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    monkeypatch.setattr(db_manager, "_async_engine", engine)
    monkeypatch.setattr(db_manager, "_async_session_factory", None)
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all)
    return engine


class Stream:
    """One in-flight request driven at ASGI level.

    Delivers ``http.disconnect`` on ``receive`` once ``disconnect()`` is awaited — what
    the ASGI server does when the client goes away — so dependency teardown runs the way
    it does in production.
    """

    def __init__(self, app: FastAPI, path: str, token: str | None = None) -> None:
        self.changed = asyncio.Event()
        self.hang_up = asyncio.Event()
        self.chunks: list[bytes] = []
        self.status: int | None = None
        self.error: str | None = None

        async def receive():
            await self.hang_up.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.start":
                self.status = message["status"]
            elif message["type"] == "http.response.body":
                self.chunks.append(message.get("body", b""))
                self.changed.set()

        headers = [(b"host", b"test")]
        if token is not None:
            headers.append((b"cookie", f"{settings.cookie_name}={token}".encode()))
        scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1",
            "method": "GET",
            "path": path,
            "raw_path": path.encode(),
            "root_path": "",
            "scheme": "http",
            "query_string": b"",
            "headers": headers,
            "client": ("127.0.0.1", 1),
            "server": ("test", 80),
            "app": app,
        }
        self.task = asyncio.create_task(app(scope, receive, send))

    async def read(self) -> bytes | None:
        """Wait for the next body chunk; ``None`` if none arrives or the app died first."""
        seen = len(self.chunks)
        while len(self.chunks) == seen and not self.task.done():
            self.changed.clear()
            try:
                await asyncio.wait_for(self.changed.wait(), 5)
            except TimeoutError:
                break
        return self.chunks[seen] if len(self.chunks) > seen else None

    async def settle(self) -> str | None:
        """Wait for the app to finish on its own; return the error it ended with, if any."""
        try:
            await asyncio.wait_for(self.task, 5)
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
            return self.error
        return None

    async def disconnect(self) -> str | None:
        """Client goes away; return the app error, if any, after teardown has run."""
        if self.task.done():
            return None
        self.hang_up.set()
        return await self.settle()
