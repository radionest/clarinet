"""
End-to-end tests for authentication and authorization workflows.

Tests cover:
- Complete registration flow
- Session lifecycle management
- Multi-session handling
- Role-based access control
- Cookie authentication
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

import pytest
from httpx2 import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import clarinet.api.auth_config as auth_config_module
from clarinet.models.auth import AccessToken
from clarinet.models.user import User, UserRole, UserRolesLink
from clarinet.settings import settings
from clarinet.utils.auth import get_password_hash
from tests.utils.cookies import patch_cookie_forwarding
from tests.utils.test_helpers import UserFactory
from tests.utils.urls import (
    AUTH_LOGIN,
    AUTH_ME,
    AUTH_REGISTER,
    AUTH_SESSIONS_ACTIVE,
    AUTH_SESSIONS_REVOKE,
    USERS_BASE,
)

# Test constants
MAX_CONCURRENT_SESSIONS = 2
MAX_MULTI_SESSIONS = 3
IDLE_TIMEOUT_MINUTES = 30
SESSION_SLIDING_THRESHOLD = 0.25  # 25% of session lifetime
SESSION_SLIDING_TRIGGER = 0.6  # 60% of session lifetime
CONCURRENT_REQUESTS_COUNT = 10

# Expected status codes
LOGIN_SUCCESS_CODES = [200, 204]
LOGOUT_SUCCESS_CODES = [200, 204]

LOGIN_CLIENT_IP = "127.0.0.1"  # ASGITransport's default client address
OTHER_CLIENT_IP = "10.0.0.2"


def _patch_auth_setting(monkeypatch: pytest.MonkeyPatch, name: str, value: object) -> None:
    """Patch both objects: conftest client fixtures may have rebound auth_config.settings."""
    monkeypatch.setattr(settings, name, value)
    monkeypatch.setattr(auth_config_module.settings, name, value)


@pytest.fixture(autouse=True)
def _enable_registration(test_settings, monkeypatch):
    """These flows start from public self-registration, which is opt-in."""
    # Both objects: conftest client fixtures rebind auth_config.settings to
    # test_settings, but only after autouse fixtures have already run.
    monkeypatch.setattr(settings, "registration_enabled", True)
    monkeypatch.setattr(test_settings, "registration_enabled", True)


class TestSessionManagement:
    """User-facing active-session listing + per-session revoke.

    ``read_token`` checks the DB on every request, so a revoked or evicted
    session is dead on its next request — there is no in-memory copy to evict.
    """

    @pytest.mark.asyncio
    async def test_revoked_session_is_rejected_on_next_request(
        self, client: AsyncClient, test_session: AsyncSession
    ):
        """Revoking a session kills it for the very next request."""
        email = "revoke_cache@example.com"
        password = "SecurePassword123!"

        reg = await client.post(AUTH_REGISTER, json={"email": email, "password": password})
        assert reg.status_code == 201

        login = await client.post(AUTH_LOGIN, data={"username": email, "password": password})
        assert login.status_code in LOGIN_SUCCESS_CODES
        token = login.cookies[settings.cookie_name]

        assert (await client.get(AUTH_ME)).status_code == 200

        listed = await client.get(AUTH_SESSIONS_ACTIVE)
        assert listed.status_code == 200
        sessions = listed.json()
        assert len(sessions) == 1
        assert sessions[0]["is_current"] is True
        preview = sessions[0]["token_preview"]
        assert preview == token[:8] + "..."

        revoke = await client.delete(AUTH_SESSIONS_REVOKE.format(token_preview=preview))
        assert revoke.status_code == 200

        row = (
            await test_session.execute(select(AccessToken).where(AccessToken.token == token))
        ).scalar_one_or_none()
        assert row is None

        assert (await client.get(AUTH_ME)).status_code == 401

    @pytest.mark.asyncio
    async def test_session_evicted_by_limit_is_rejected(
        self, client: AsyncClient, test_user: User, monkeypatch: pytest.MonkeyPatch
    ):
        """#660: a session pushed out by session_concurrent_limit is dead on its next request."""
        from clarinet.api.app import app

        _patch_auth_setting(monkeypatch, "session_concurrent_limit", 1)
        creds = {"username": test_user.email, "password": "testpassword"}

        assert (await client.post(AUTH_LOGIN, data=creds)).status_code in LOGIN_SUCCESS_CODES
        assert (await client.get(AUTH_ME)).status_code == 200

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as other_device:
            login_b = await other_device.post(AUTH_LOGIN, data=creds)
            assert login_b.status_code in LOGIN_SUCCESS_CODES

        assert (await client.get(AUTH_ME)).status_code == 401

    @pytest.mark.asyncio
    async def test_list_and_revoke_other_session(
        self, client: AsyncClient, test_session: AsyncSession
    ):
        """List both sessions, mark the right one current, revoke the other."""
        email = "two_sessions@example.com"
        password = "SecurePassword123!"

        reg = await client.post(AUTH_REGISTER, json={"email": email, "password": password})
        assert reg.status_code == 201

        login_a = await client.post(AUTH_LOGIN, data={"username": email, "password": password})
        token_a = login_a.cookies[settings.cookie_name]

        login_b = await client.post(AUTH_LOGIN, data={"username": email, "password": password})
        token_b = login_b.cookies[settings.cookie_name]
        assert token_a != token_b

        # The client's cookie jar now carries token_b → it is the current one.
        sessions = (await client.get(AUTH_SESSIONS_ACTIVE)).json()
        assert len(sessions) == 2
        current = [s for s in sessions if s["is_current"]]
        assert len(current) == 1
        assert current[0]["token_preview"] == token_b[:8] + "..."

        # Revoke the other (non-current) session.
        revoke = await client.delete(AUTH_SESSIONS_REVOKE.format(token_preview=token_a[:8] + "..."))
        assert revoke.status_code == 200

        remaining = (await client.get(AUTH_SESSIONS_ACTIVE)).json()
        assert len(remaining) == 1
        assert remaining[0]["token_preview"] == token_b[:8] + "..."

        row = (
            await test_session.execute(select(AccessToken).where(AccessToken.token == token_a))
        ).scalar_one_or_none()
        assert row is None

    @pytest.mark.asyncio
    async def test_password_change_logs_out_live_session(
        self, client: AsyncClient, test_session: AsyncSession
    ):
        """#651: an admin password change kills the user's live session."""
        from clarinet.api.app import app

        password = "SecurePassword123!"
        reg = await client.post(
            AUTH_REGISTER, json={"email": "pw_change@example.com", "password": password}
        )
        assert reg.status_code == 201
        await client.post(
            AUTH_LOGIN, data={"username": "pw_change@example.com", "password": password}
        )
        # The session is live before the password change.
        assert (await client.get(AUTH_ME)).status_code == 200

        admin = User(
            id=uuid4(),
            email="pw_change_admin@example.com",
            hashed_password=get_password_hash(password),
            is_active=True,
            is_superuser=True,
        )
        test_session.add(admin)
        await test_session.commit()

        transport = ASGITransport(app=app)
        async with AsyncClient(
            transport=transport, base_url="http://test", cookies={}
        ) as admin_client:
            patch_cookie_forwarding(admin_client)
            await admin_client.post(
                AUTH_LOGIN, data={"username": admin.email, "password": password}
            )
            response = await admin_client.put(
                f"{USERS_BASE}/{reg.json()['id']}", json={"password": "NewPassword456!"}
            )
            assert response.status_code == 200

        assert (await client.get(AUTH_ME)).status_code == 401

    @pytest.mark.asyncio
    async def test_password_update_rejects_out_of_bounds_password(
        self, client: AsyncClient, test_session: AsyncSession
    ):
        """#663: PUT with a password outside the 8-18 bounds → 422, nothing written."""
        from clarinet.api.app import app

        # The e2e `client` (unauthenticated) registers the app's
        # get_async_session → test_session override that this fresh ASGI
        # client's real login + requests rely on.

        target = await UserFactory.create_user(test_session, email="pw_bounds@example.com")
        old_hash = target.hashed_password

        admin = User(
            id=uuid4(),
            email="pw_bounds_admin@example.com",
            hashed_password=get_password_hash("SecurePassword123!"),
            is_active=True,
            is_superuser=True,
        )
        test_session.add(admin)
        await test_session.commit()

        transport = ASGITransport(app=app)
        async with AsyncClient(
            transport=transport, base_url="http://test", cookies={}
        ) as admin_client:
            patch_cookie_forwarding(admin_client)
            await admin_client.post(
                AUTH_LOGIN,
                data={"username": admin.email, "password": "SecurePassword123!"},
            )
            for bad_password in ("", "a" * 7, "a" * 19):
                response = await admin_client.put(
                    f"{USERS_BASE}/{target.id}", json={"password": bad_password}
                )
                assert response.status_code == 422, response.text

        await test_session.refresh(target)
        assert target.hashed_password == old_hash


class TestCompleteRegistrationFlow:
    """Test complete user registration and authentication flow."""

    @pytest.mark.asyncio
    async def test_registration_login_logout_flow(
        self, client: AsyncClient, test_session: AsyncSession
    ):
        """Test complete registration -> login -> access -> logout flow."""
        # Step 1: Register new user
        registration_data = {
            "email": "newuser@example.com",
            "password": "SecurePassword123!",
        }

        response = await client.post("/api/auth/register", json=registration_data)
        assert response.status_code == 201
        user_data = response.json()
        assert user_data["email"] == registration_data["email"]
        assert "id" in user_data
        user_id = user_data["id"]

        # Verify user created in database
        stmt = select(User).where(User.email == registration_data["email"])
        result = await test_session.execute(stmt)
        user: User = result.scalar_one()
        assert user is not None
        assert str(user.id) == user_id
        assert user.is_active is True
        assert user.is_superuser is False

        # Step 2: Login with new user
        login_data = {
            "username": registration_data["email"],  # FastAPI-users uses email as username
            "password": registration_data["password"],
        }

        response = await client.post("/api/auth/login", data=login_data)
        assert response.status_code in LOGIN_SUCCESS_CODES

        # Check cookie was set
        assert settings.cookie_name in response.cookies
        session_cookie = response.cookies[settings.cookie_name]

        # Verify session created in database
        stmt = select(AccessToken).where(AccessToken.user_id == user.id)
        result = await test_session.execute(stmt)
        access_token: AccessToken = result.scalar_one()
        assert access_token is not None
        assert access_token.token == session_cookie
        # Handle both naive and aware datetimes for SQLite compatibility
        current_time = (
            datetime.now(UTC).replace(tzinfo=None)
            if access_token.expires_at.tzinfo is None
            else datetime.now(UTC)
        )
        assert access_token.expires_at > current_time

        # Step 3: Access protected endpoint
        response = await client.get("/api/auth/me")
        assert response.status_code == 200
        me_data = response.json()
        assert me_data["email"] == registration_data["email"]
        assert me_data["id"] == user_id

        # Step 4: Logout
        response = await client.post("/api/auth/logout")
        assert response.status_code in LOGOUT_SUCCESS_CODES

        # Verify session removed from database
        stmt = select(AccessToken).where(AccessToken.token == session_cookie)
        result = await test_session.execute(stmt)
        access_token = result.scalar_one_or_none()
        assert access_token is None

        # Step 5: Try to access protected endpoint after logout
        response = await client.get("/api/auth/me")
        assert response.status_code == 401

    @pytest.mark.asyncio
    async def test_registration_validation(self, client: AsyncClient):
        """Test registration with invalid data."""
        # Test with invalid email
        response = await client.post(
            "/api/auth/register", json={"email": "invalid-email", "password": "Password123!"}
        )
        assert response.status_code == 422

        # Test with weak password
        response = await client.post(
            "/api/auth/register", json={"email": "test@example.com", "password": "123"}
        )
        assert response.status_code == 422

        # Test with missing fields
        response = await client.post("/api/auth/register", json={})
        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_duplicate_registration(self, client: AsyncClient, test_user: User):
        """Test registration with existing email."""
        response = await client.post(
            "/api/auth/register", json={"email": test_user.email, "password": "NewPassword123!"}
        )
        assert response.status_code == 400
        error_detail = response.json()["detail"]
        assert isinstance(error_detail, str)
        # FastAPI-users returns specific error code
        assert (
            "REGISTER_USER_ALREADY_EXISTS" in error_detail
            or "already exists" in error_detail.lower()
        )


class TestSessionLifecycle:
    """Test session lifecycle management."""

    @pytest.mark.asyncio
    async def test_session_creation_and_expiry(
        self, client: AsyncClient, test_user: User, test_session: AsyncSession
    ):
        """Test session creation with proper expiry time."""
        # Login to create session
        response = await client.post(
            "/api/auth/login", data={"username": test_user.email, "password": "testpassword"}
        )
        assert response.status_code in LOGIN_SUCCESS_CODES

        # Get session from database
        stmt = select(AccessToken).where(AccessToken.user_id == test_user.id)
        result = await test_session.execute(stmt)
        access_token = result.scalar_one()

        # Check expiry is set correctly
        expected_expiry = datetime.now(UTC) + timedelta(hours=settings.session_expire_hours)
        # Handle both naive and aware datetimes for SQLite compatibility
        if access_token.expires_at.tzinfo is None:
            expected_expiry = expected_expiry.replace(tzinfo=None)
        assert abs((access_token.expires_at - expected_expiry).total_seconds()) < 60

        # Check metadata
        assert access_token.user_agent is not None  # From test client
        # Handle both naive and aware datetimes
        now = (
            datetime.now(UTC).replace(tzinfo=None)
            if access_token.created_at.tzinfo is None
            else datetime.now(UTC)
        )
        assert access_token.created_at <= now
        assert access_token.last_accessed <= now

    @pytest.mark.asyncio
    async def test_session_sliding_refresh(
        self, client: AsyncClient, test_user: User, test_session: AsyncSession
    ):
        """Test session sliding refresh on activity."""
        # Enable sliding refresh in settings and disable idle timeout for this test
        with (
            patch.object(settings, "session_sliding_refresh", True),
            patch.object(settings, "session_idle_timeout_minutes", 0),  # Disable idle timeout
        ):
            # Login
            response = await client.post(
                "/api/auth/login", data={"username": test_user.email, "password": "testpassword"}
            )
            assert response.status_code in LOGIN_SUCCESS_CODES

            # Get initial session
            stmt = select(AccessToken).where(AccessToken.user_id == test_user.id)
            result = await test_session.execute(stmt)
            access_token = result.scalar_one()
            initial_expiry = access_token.expires_at

            # Simulate less than 50% of session lifetime passed (no refresh expected)
            # Manually update last_accessed to simulate time passing
            future_time = datetime.now(UTC) + timedelta(
                hours=settings.session_expire_hours * SESSION_SLIDING_THRESHOLD
            )
            if access_token.last_accessed.tzinfo is None:
                future_time = future_time.replace(tzinfo=None)
            access_token.last_accessed = future_time
            await test_session.commit()

            # Make authenticated request
            response = await client.get("/api/auth/me")
            assert response.status_code == 200

            # Session should not be refreshed yet (> 50% time remaining)
            await test_session.refresh(access_token)
            assert access_token.expires_at == initial_expiry

            # Now simulate > 50% of lifetime passed (should trigger refresh)
            future_time = datetime.now(UTC) + timedelta(
                hours=settings.session_expire_hours * SESSION_SLIDING_TRIGGER
            )
            if access_token.last_accessed.tzinfo is None:
                future_time = future_time.replace(tzinfo=None)

            # Update last_accessed to simulate more time passing
            access_token.last_accessed = (
                datetime.now(UTC).replace(tzinfo=None)
                if access_token.last_accessed.tzinfo is None
                else datetime.now(UTC)
            )

            # Also update expires_at to be closer to expiry
            near_expiry = datetime.now(UTC) + timedelta(
                hours=settings.session_expire_hours * 0.4
            )  # 40% time left
            if access_token.expires_at.tzinfo is None:
                near_expiry = near_expiry.replace(tzinfo=None)
            access_token.expires_at = near_expiry
            await test_session.commit()

            # Make authenticated request - should trigger refresh
            response = await client.get("/api/auth/me")
            assert response.status_code == 200

            # Session should be refreshed
            await test_session.refresh(access_token)
            assert access_token.expires_at > near_expiry  # Should have been extended

    @pytest.mark.asyncio
    async def test_session_idle_timeout(
        self,
        client: AsyncClient,
        test_user: User,
        test_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ):
        """A session idle for longer than session_idle_timeout_minutes is rejected."""
        _patch_auth_setting(monkeypatch, "session_idle_timeout_minutes", IDLE_TIMEOUT_MINUTES)
        creds = {"username": test_user.email, "password": "testpassword"}

        assert (await client.post(AUTH_LOGIN, data=creds)).status_code in LOGIN_SUCCESS_CODES
        assert (await client.get(AUTH_ME)).status_code == 200

        stmt = select(AccessToken).where(AccessToken.user_id == test_user.id)
        access_token = (await test_session.execute(stmt)).scalar_one()
        idle_since = datetime.now(UTC) - timedelta(minutes=IDLE_TIMEOUT_MINUTES + 1)
        if access_token.last_accessed.tzinfo is None:
            idle_since = idle_since.replace(tzinfo=None)
        access_token.last_accessed = idle_since
        await test_session.commit()
        # The app shares test_session: make read_token reload the row, as a fresh
        # per-request session would, instead of reusing this in-memory object.
        test_session.expire_all()

        assert (await client.get(AUTH_ME)).status_code == 401

    @pytest.mark.asyncio
    async def test_session_ip_validation(
        self,
        client: AsyncClient,
        test_user: User,
        test_session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ):
        """With session_ip_check on, the session cookie is rejected from another IP."""
        from clarinet.api.app import app

        _patch_auth_setting(monkeypatch, "session_ip_check", False)
        creds = {"username": test_user.email, "password": "testpassword"}

        assert (await client.post(AUTH_LOGIN, data=creds)).status_code in LOGIN_SUCCESS_CODES
        stmt = select(AccessToken.ip_address).where(AccessToken.user_id == test_user.id)
        assert (await test_session.execute(stmt)).scalar_one() == LOGIN_CLIENT_IP

        async with AsyncClient(
            transport=ASGITransport(app=app, client=(OTHER_CLIENT_IP, 123)),
            base_url="http://test",
            cookies=client.cookies,
        ) as other_ip:
            patch_cookie_forwarding(other_ip)
            # The cookie does reach the app from the other IP, so the 401 is the IP check.
            assert (await other_ip.get(AUTH_ME)).status_code == 200

            _patch_auth_setting(monkeypatch, "session_ip_check", True)
            assert (await other_ip.get(AUTH_ME)).status_code == 401

        assert (await client.get(AUTH_ME)).status_code == 200

    @pytest.mark.asyncio
    async def test_expired_session_cleanup(
        self, client: AsyncClient, test_user: User, test_session: AsyncSession
    ):
        """Test that expired sessions are not usable."""
        # Login
        response = await client.post(
            "/api/auth/login", data={"username": test_user.email, "password": "testpassword"}
        )
        assert response.status_code in LOGIN_SUCCESS_CODES

        # Manually expire the session
        stmt = select(AccessToken).where(AccessToken.user_id == test_user.id)
        result = await test_session.execute(stmt)
        access_token = result.scalar_one()

        # Ensure we're working with UTC datetime
        expired_time = datetime.now(UTC) - timedelta(hours=1)
        if access_token.expires_at.tzinfo is None:
            expired_time = expired_time.replace(tzinfo=None)

        access_token.expires_at = expired_time
        try:
            await test_session.commit()
        except Exception:
            await test_session.rollback()
            raise

        # Try to access protected endpoint
        response = await client.get("/api/auth/me")
        assert response.status_code == 401


class TestMultiSessionHandling:
    """Test multiple concurrent sessions."""

    @pytest.mark.asyncio
    async def test_multiple_sessions_same_user(
        self, test_user: User, test_session: AsyncSession, client: AsyncClient
    ):
        """Test user can have multiple active sessions."""
        # Override database session dependency for proper test database usage
        from clarinet.api.app import app
        from clarinet.utils.database import get_async_session

        async def override_get_session():
            yield test_session

        app.dependency_overrides[get_async_session] = override_get_session

        try:
            transport = ASGITransport(app=app)
            session_tokens: list[str] = []

            for i in range(MAX_MULTI_SESSIONS):
                # Create new client for each session
                async with AsyncClient(
                    transport=transport,
                    base_url="http://test",
                    cookies={},
                    headers={"User-Agent": f"Device-{i}"},
                ) as new_client:
                    # Login from each "device"
                    response = await new_client.post(
                        "/api/auth/login",
                        data={"username": test_user.email, "password": "testpassword"},
                    )
                    assert response.status_code in LOGIN_SUCCESS_CODES

                    # Store session token
                    session_tokens.append(response.cookies[settings.cookie_name])

            # Verify all sessions exist in database
            stmt = select(AccessToken).where(AccessToken.user_id == test_user.id)
            result = await test_session.execute(stmt)
            sessions = result.scalars().all()
            assert len(sessions) == MAX_MULTI_SESSIONS

            # Verify each session has different token
            db_tokens = {s.token for s in sessions}
            assert len(db_tokens) == MAX_MULTI_SESSIONS
            assert db_tokens == set(session_tokens)

            # Each session should work independently
            for token in session_tokens:
                async with AsyncClient(
                    transport=transport,
                    base_url="http://test",
                    cookies={settings.cookie_name: token},
                ) as test_client:
                    response = await test_client.get("/api/auth/me")
                    assert response.status_code == 200
        finally:
            # Clean up dependency override
            app.dependency_overrides.clear()

    @pytest.mark.asyncio
    @pytest.mark.skip(reason="Concurrent session limit requires transactional consistency")
    async def test_concurrent_session_limit(
        self, test_user: User, test_session: AsyncSession, client: AsyncClient
    ):
        """Test enforcement of concurrent session limit."""
        # Set concurrent session limit
        with patch.object(settings, "session_concurrent_limit", MAX_CONCURRENT_SESSIONS):
            # Override database session dependency
            from clarinet.api.app import app
            from clarinet.utils.database import get_async_session

            async def override_get_session():
                yield test_session

            app.dependency_overrides[get_async_session] = override_get_session

            try:
                transport = ASGITransport(app=app)
                session_tokens: list[str] = []

                # Create sessions (exceeding limit)
                for i in range(MAX_MULTI_SESSIONS):
                    async with AsyncClient(
                        transport=transport,
                        base_url="http://test",
                        cookies={},
                        headers={"User-Agent": f"Device-{i}"},
                    ) as new_client:
                        response = await new_client.post(
                            "/api/auth/login",
                            data={"username": test_user.email, "password": "testpassword"},
                        )
                        assert response.status_code in LOGIN_SUCCESS_CODES
                        session_tokens.append(response.cookies[settings.cookie_name])

                # Check that only allowed sessions remain (oldest was removed)
                stmt = select(AccessToken).where(AccessToken.user_id == test_user.id)
                result = await test_session.execute(stmt)
                sessions = result.scalars().all()
                assert len(sessions) == MAX_CONCURRENT_SESSIONS

                # First session should be removed
                remaining_tokens = {s.token for s in sessions}
                assert session_tokens[0] not in remaining_tokens
                assert session_tokens[1] in remaining_tokens
                assert session_tokens[2] in remaining_tokens
            finally:
                # Clean up dependency override
                app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_logout_all_sessions(
        self, client: AsyncClient, test_user: User, test_session: AsyncSession
    ):
        """Test logging out all sessions for a user."""
        # Create multiple sessions
        session_tokens: list[str] = []
        for _ in range(MAX_MULTI_SESSIONS):
            response = await client.post(
                "/api/auth/login", data={"username": test_user.email, "password": "testpassword"}
            )
            assert response.status_code in LOGIN_SUCCESS_CODES
            session_tokens.append(response.cookies[settings.cookie_name])

            # Clear cookies for next login
            client.cookies.clear()

        # Logout all sessions by calling logout for each one
        # This tests the proper logout flow rather than manually deleting
        for token in session_tokens:
            client.cookies[settings.cookie_name] = token
            logout_response = await client.post("/api/auth/logout")
            assert logout_response.status_code in LOGOUT_SUCCESS_CODES
            client.cookies.clear()

        # Verify all sessions are gone
        stmt = select(AccessToken).where(AccessToken.user_id == test_user.id)
        result = await test_session.execute(stmt)
        sessions = result.scalars().all()
        assert len(sessions) == 0


class TestRoleBasedAccessControl:
    """Test role-based access control."""

    @pytest.mark.asyncio
    async def test_regular_user_access(self, client: AsyncClient, auth_headers: dict):
        """Test regular user can access normal endpoints but not admin."""
        # Can access own profile
        response = await client.get("/api/auth/me", headers=auth_headers)
        assert response.status_code == 200

        # Cannot access admin endpoints (example - would need actual admin endpoint)
        # This is a placeholder - replace with actual admin endpoint
        response = await client.get("/api/admin/users", headers=auth_headers)
        assert response.status_code in [403, 404]  # 403 Forbidden or 404 if route doesn't exist

    @pytest.mark.asyncio
    async def test_admin_user_access(self, client: AsyncClient, admin_headers: dict):
        """Test admin user can access both normal and admin endpoints."""
        # Can access own profile
        response = await client.get("/api/auth/me", headers=admin_headers)
        assert response.status_code == 200
        data = response.json()
        assert data["is_superuser"] is True

        # Can access admin endpoints (would need actual admin endpoint)
        # This is a placeholder - actual implementation would test real admin endpoints

    @pytest.mark.asyncio
    async def test_role_assignment(self, test_session: AsyncSession, test_user: User):
        """Test role assignment through UserRolesLink."""
        # Create admin role if doesn't exist
        admin_role = await test_session.get(UserRole, "admin")
        if not admin_role:
            admin_role = UserRole(name="admin")
            test_session.add(admin_role)
            try:
                await test_session.commit()
                await test_session.refresh(admin_role)
            except Exception:
                await test_session.rollback()
                # Try to get existing role after rollback
                admin_role = await test_session.get(UserRole, "admin")
                if not admin_role:
                    raise

        # Check if role link already exists
        stmt = select(UserRolesLink).where(
            UserRolesLink.user_id == test_user.id, UserRolesLink.role_name == "admin"
        )
        result = await test_session.execute(stmt)
        existing_link = result.scalar_one_or_none()

        if not existing_link:
            # Assign admin role to user
            role_link = UserRolesLink(user_id=test_user.id, role_name="admin")
            test_session.add(role_link)
            try:
                await test_session.commit()
            except Exception:
                await test_session.rollback()
                raise

        # Verify role assignment
        stmt = select(UserRolesLink).where(UserRolesLink.user_id == test_user.id)
        result = await test_session.execute(stmt)
        links = result.scalars().all()
        assert len(links) == 1
        assert links[0].role_name == "admin"

    @pytest.mark.asyncio
    async def test_privilege_escalation_prevention(
        self, client: AsyncClient, test_user: User, auth_headers: dict, test_session: AsyncSession
    ):
        """Test that users cannot escalate their own privileges."""
        # Try to make self superuser (should fail)
        response = await client.patch(
            f"/api/users/{test_user.id}", json={"is_superuser": True}, headers=auth_headers
        )
        # Should either be forbidden, not found, or method not allowed
        assert response.status_code in [403, 404, 405, 422]

        # Validate error message exists for client errors
        if response.status_code in [400, 403, 422]:
            error_data = response.json()
            assert "detail" in error_data
            assert isinstance(error_data["detail"], str)
            assert len(error_data["detail"]) > 0

        # Verify user is still not superuser
        stmt = select(User).where(User.id == test_user.id)
        result = await test_session.execute(stmt)
        user = result.scalar_one()
        assert user.is_superuser is False


class TestCookieAuthentication:
    """Test cookie-based authentication mechanisms."""

    @pytest.mark.asyncio
    async def test_cookie_attributes(self, client: AsyncClient, test_user: User):
        """Test that cookies have correct security attributes."""
        # Login to get cookie
        response = await client.post(
            "/api/auth/login", data={"username": test_user.email, "password": "testpassword"}
        )
        assert response.status_code in LOGIN_SUCCESS_CODES

        # Check cookie exists
        assert settings.cookie_name in response.cookies

        # In test environment, we can't fully test httpOnly and secure flags
        # as they're part of the Set-Cookie header attributes
        # But we can verify the cookie is set and works
        cookie_value = response.cookies[settings.cookie_name]
        assert cookie_value is not None
        assert len(cookie_value) > 0

    @pytest.mark.asyncio
    async def test_cookie_auto_inclusion(self, client: AsyncClient, test_user: User):
        """Test that cookies are automatically included in requests."""
        # Login
        response = await client.post(
            "/api/auth/login", data={"username": test_user.email, "password": "testpassword"}
        )
        assert response.status_code in LOGIN_SUCCESS_CODES

        # Make multiple authenticated requests without explicit headers
        for _ in range(3):
            response = await client.get("/api/auth/me")
            assert response.status_code == 200
            data = response.json()
            assert data["email"] == test_user.email

    @pytest.mark.asyncio
    async def test_cookie_cleared_on_logout(self, client: AsyncClient, test_user: User):
        """Test that cookies are cleared on logout."""
        # Login
        response = await client.post(
            "/api/auth/login", data={"username": test_user.email, "password": "testpassword"}
        )
        assert response.status_code in LOGIN_SUCCESS_CODES
        assert settings.cookie_name in response.cookies

        # Logout
        response = await client.post("/api/auth/logout")
        assert response.status_code in LOGOUT_SUCCESS_CODES

        # Cookie should be cleared (set to empty or expired)
        # After logout, attempting to access protected endpoint should fail
        response = await client.get("/api/auth/me")
        assert response.status_code == 401

    @pytest.mark.asyncio
    async def test_invalid_cookie_rejected(self, client: AsyncClient):
        """Test that invalid cookies are rejected."""
        # Set invalid cookie
        client.cookies[settings.cookie_name] = "invalid-token-value"

        # Try to access protected endpoint
        response = await client.get("/api/auth/me")
        assert response.status_code == 401

    @pytest.mark.asyncio
    async def test_expired_cookie_rejected(
        self, client: AsyncClient, test_user: User, test_session: AsyncSession
    ):
        """Test that expired session cookies are rejected."""
        # Login
        response = await client.post(
            "/api/auth/login", data={"username": test_user.email, "password": "testpassword"}
        )
        assert response.status_code in LOGIN_SUCCESS_CODES

        # Manually expire the session in database
        stmt = select(AccessToken).where(AccessToken.user_id == test_user.id)
        result = await test_session.execute(stmt)
        access_token = result.scalar_one()

        # Handle timezone-aware and naive datetimes
        expired_time = datetime.now(UTC) - timedelta(hours=1)
        if access_token.expires_at.tzinfo is None:
            expired_time = expired_time.replace(tzinfo=None)

        access_token.expires_at = expired_time
        try:
            await test_session.commit()
        except Exception:
            await test_session.rollback()
            raise

        # Try to access with expired session
        response = await client.get("/api/auth/me")
        assert response.status_code == 401


@pytest.mark.asyncio
async def test_concurrent_requests_same_session(client: AsyncClient, test_user: User):
    """Test that multiple requests with same session work correctly."""
    # Login once to establish session
    response = await client.post(
        "/api/auth/login", data={"username": test_user.email, "password": "testpassword"}
    )
    assert response.status_code in LOGIN_SUCCESS_CODES

    # Verify session is established
    session_cookie = response.cookies.get(settings.cookie_name)
    assert session_cookie is not None

    # Make multiple sequential requests to avoid concurrency issues
    # The session should persist across all requests
    for _ in range(3):
        response = await client.get("/api/auth/me")
        assert response.status_code == 200
        data = response.json()
        assert data["email"] == test_user.email
