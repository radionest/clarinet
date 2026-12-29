"""
Database utilities for the Clarinet framework.

This module provides database connection management, session handling,
and utilities for database operations.
"""

from collections.abc import AsyncGenerator
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from .db_manager import db_manager


def init_async_engine() -> None:
    """Initialize the async database engine and session factory.

    This function exists for backward compatibility.
    The DatabaseManager handles initialization lazily.
    """
    # DatabaseManager handles lazy initialization
    # This function is now a no-op for compatibility
    pass


async def create_db_and_tables_async() -> None:
    """Create database tables asynchronously."""
    await db_manager.create_db_and_tables_async()


async def get_async_session() -> AsyncGenerator[AsyncSession]:
    """Get an async database session as a FastAPI dependency.

    Use SessionDep in FastAPI routes; get_async_session is wrapped by it with scope="function".

    Usage:
        @app.get("/items")
        async def get_items(session: SessionDep):
            result = await session.execute(select(Item))
            return result.scalars().all()

    Yields:
        AsyncSession: SQLModel async session
    """
    async for session in db_manager.get_async_session():
        yield session


# The one declaration of the per-request session. ``scope="function"`` ends the
# dependency right after the path operation function, before the response is sent,
# so a StreamingResponse or BackgroundTasks never keeps a pooled connection open
# (#673). Never declare ``Depends(get_async_session)`` elsewhere: a second
# declaration under another scope widens the lifetime for every route using both.
SessionDep = Annotated[AsyncSession, Depends(get_async_session, scope="function")]
