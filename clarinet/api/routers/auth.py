"""
Simplified authentication router using fastapi-users.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Cookie, Depends, HTTPException, Path, Request
from pydantic import BaseModel
from sqlalchemy import CursorResult, select, update
from sqlmodel import col

from clarinet.api.auth_config import (
    DatabaseStrategy,
    UserManager,
    auth_backend,
    current_active_user,
    fastapi_users,
    get_user_db,
    require_registration_enabled,
)
from clarinet.api.dependencies import require_role_holder
from clarinet.models.auth import AccessToken
from clarinet.models.user import User, UserCreate, UserRead
from clarinet.settings import settings
from clarinet.utils.database import SessionDep
from clarinet.utils.logger import logger
from clarinet.utils.session import emit_offline_if_last


class SessionInfo(BaseModel):
    """Information about a user session."""

    token_preview: str
    created_at: datetime
    expires_at: datetime
    last_accessed: datetime
    user_agent: str | None
    ip_address: str | None
    is_current: bool = False


class SessionRefreshResponse(BaseModel):
    """Response for session refresh."""

    expires_at: datetime
    extended_by_hours: int


# Use ready-made routers from fastapi-users
router = APIRouter(
    tags=["auth"],
    responses={
        400: {"description": "Bad request"},
        401: {"description": "Not authenticated"},
        422: {"description": "Validation error"},
    },
)

# Add standard endpoints (login, logout)
router.include_router(
    fastapi_users.get_auth_router(auth_backend),
)

# User registration (403 unless settings.registration_enabled)
router.include_router(
    fastapi_users.get_register_router(UserRead, UserCreate),
    dependencies=[Depends(require_registration_enabled)],
    responses={403: {"description": "Self-registration is disabled"}},
)


# Additional endpoints
@router.get("/me", response_model=UserRead)
async def get_me(user: User = Depends(current_active_user)) -> User:
    """Get current user."""
    return user


# Cookie-only on purpose — not ``current_active_user``, which also honours
# ``X-Internal-Token``. nginx caches this verdict per session cookie
# (``{base_path}:$cookie_...``), so a cookie-less, token-authenticated 200 would be
# stored under the cookie-less key and admit anonymous callers until it expires.
_cookie_user = fastapi_users.current_user(active=True)


@router.get("/dicomweb-access", responses={403: {"description": "No role assigned"}})
async def check_dicomweb_access(user: User = Depends(_cookie_user)) -> dict[str, bool]:
    """nginx ``auth_request`` target for the external DICOMweb backend.

    With ``dicomweb_backend = "external"`` images are served by the PACS behind
    nginx and never pass the ``/dicom-web`` router, so its role gate has to be
    reproduced here: same check, status only (200 / 401 / 403). Pointing
    ``auth_request`` at ``/session/validate`` instead admits any active
    session, role-less ones included.

    Deliberately 200 rather than 204: the documented nginx authz cache is
    ``proxy_cache_valid 200 10s``, so another 2xx would go uncached and cost a
    round-trip per image frame.
    """
    require_role_holder(user)
    return {"allowed": True}


@router.get("/session/validate", response_model=UserRead)
async def validate_session(
    request: Request,
    session: SessionDep,
    session_token: str | None = Cookie(None, alias=settings.cookie_name),
) -> User:
    """Validate existing session from cookie.

    Used by frontend to restore session on page load.
    """
    if not session_token:
        raise HTTPException(status_code=401, detail="No session cookie found")

    # Use the enhanced strategy to validate token
    strategy = DatabaseStrategy(session, request)
    # Get user manager through dependency injection
    user_db = await get_user_db(session)
    user_manager = UserManager(user_db)
    user = await strategy.read_token(session_token, user_manager)

    if not user:
        raise HTTPException(status_code=401, detail="Invalid or expired session")

    if not user.is_active:
        raise HTTPException(status_code=403, detail="User account is inactive")

    return user


@router.post("/session/refresh", response_model=SessionRefreshResponse)
async def refresh_session(
    session: SessionDep,
    user: User = Depends(current_active_user),
    session_token: str | None = Cookie(None, alias=settings.cookie_name),
) -> SessionRefreshResponse:
    """Explicitly refresh the current session expiration.

    Useful for "keep me logged in" functionality.
    """
    if not session_token:
        raise HTTPException(status_code=401, detail="No session cookie found")

    stmt = select(AccessToken).where(
        AccessToken.token == session_token,  # type:ignore[arg-type]
        AccessToken.user_id == user.id,  # type:ignore[arg-type]
    )
    result = await session.execute(stmt)
    access_token = result.scalar_one_or_none()

    if not access_token:
        raise HTTPException(status_code=401, detail="Session not found")

    # Extend expiration
    new_expiry = datetime.now(UTC) + timedelta(hours=settings.session_expire_hours)

    # Check absolute timeout
    if settings.session_absolute_timeout_days > 0:
        max_age = timedelta(days=settings.session_absolute_timeout_days)
        # Ensure created_at is timezone-aware
        created_at = access_token.created_at
        if created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=UTC)
        absolute_limit = created_at + max_age
        new_expiry = min(new_expiry, absolute_limit)

    # Core UPDATE, not an ORM flush — a row deleted between the SELECT and this
    # write (logout, revoke, session-limit eviction) matches 0 rows instead of
    # raising StaleDataError -> 500 (#672, same race as #665 in read_token).
    update_stmt = (
        update(AccessToken)
        .where(col(AccessToken.token) == session_token)
        .values(expires_at=new_expiry, last_accessed=datetime.now(UTC))
    )
    update_result: CursorResult[Any] = await session.execute(update_stmt)  # type: ignore[assignment]
    await session.commit()
    if update_result.rowcount == 0:
        raise HTTPException(status_code=401, detail="Session not found")

    logger.info(f"Session manually refreshed for user {user.id}")

    return SessionRefreshResponse(
        expires_at=new_expiry,
        extended_by_hours=settings.session_expire_hours,
    )


@router.get("/sessions/active", response_model=list[SessionInfo])
async def get_active_sessions(
    session: SessionDep,
    user: User = Depends(current_active_user),
    session_token: str | None = Cookie(None, alias=settings.cookie_name),
) -> list[SessionInfo]:
    """Get all active sessions for the current user.

    Allows users to see and manage their sessions.
    """
    stmt = (
        select(AccessToken)
        .where(
            col(AccessToken.user_id) == user.id,
            col(AccessToken.expires_at) > datetime.now(UTC),
        )
        .order_by(col(AccessToken.last_accessed).desc())
    )

    result = await session.execute(stmt)
    sessions = result.scalars().all()

    return [
        SessionInfo(
            token_preview=token.token[:8] + "...",
            created_at=token.created_at,
            expires_at=token.expires_at,
            last_accessed=token.last_accessed,
            user_agent=token.user_agent,
            ip_address=token.ip_address,
            is_current=(token.token == session_token),
        )
        for token in sessions
    ]


@router.delete(
    "/sessions/{token_preview}",
    responses={
        404: {"description": "Session not found"},
        409: {"description": "Multiple sessions match this preview"},
    },
)
async def revoke_session(
    session: SessionDep,
    token_preview: str = Path(..., pattern=r"^.+\.\.\.$", min_length=4),
    user: User = Depends(current_active_user),
) -> dict[str, Any]:
    """Revoke a specific session.

    Allows users to manage their active sessions for security.
    """
    token_start = token_preview[:-3]  # Remove "..."

    # Find matching tokens
    stmt = select(AccessToken).where(
        col(AccessToken.user_id) == user.id,
        col(AccessToken.token).startswith(token_start),
    )
    result = await session.execute(stmt)
    access_tokens = result.scalars().all()

    if not access_tokens:
        raise HTTPException(status_code=404, detail="Session not found")

    if len(access_tokens) > 1:
        raise HTTPException(
            status_code=409,
            detail="Multiple sessions match this preview. Please use full token.",
        )

    revoked = access_tokens[0]
    await session.delete(revoked)
    await session.commit()

    logger.info(
        f"User {user.id} revoked session {token_preview}",
        extra={"user_id": str(user.id), "token_preview": token_preview},
    )

    # sse-capture: session lifecycle (AccessToken not ORM-captured)
    await emit_offline_if_last(session, user.id)

    return {"status": "success", "message": "Session revoked successfully"}
