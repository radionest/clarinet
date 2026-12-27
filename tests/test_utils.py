"""Tests for utility modules — common, validation, session, admin."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
import pytest_asyncio

from clarinet.models.auth import AccessToken
from clarinet.models.user import User
from clarinet.utils.auth import get_password_hash, verify_password

# ===================================================================
# Common utilities
# ===================================================================


class TestCommon:
    """Tests for clarinet.utils.common."""

    def test_timing_decorator(self, capsys):
        from clarinet.utils.common import timing

        @timing
        def add(a: int, b: int) -> int:
            return a + b

        result = add(1, 2)
        assert result == 3
        captured = capsys.readouterr()
        assert "func:'add'" in captured.out
        assert "sec" in captured.out

    def test_copy_object_decorator(self):
        from clarinet.utils.common import copy_object

        class Builder:
            def __init__(self, value: int = 0):
                self.value = value

            @copy_object
            def add(self, n: int):
                self.value += n
                return self

        original = Builder(10)
        result = original.add(5)
        assert result.value == 15
        assert original.value == 10  # Original unchanged


# ===================================================================
# Validation utilities
# ===================================================================


class TestValidation:
    """Tests for clarinet.utils.validation."""

    def test_validate_valid_json(self):
        from clarinet.utils.validation import validate_json_by_schema

        schema = {"type": "object", "properties": {"name": {"type": "string"}}}
        # validate_json_by_schema returns None on success (raises on failure)
        validate_json_by_schema({"name": "Alice"}, schema)

    def test_validate_invalid_json(self):
        from clarinet.exceptions.domain import RecordDataValidationError
        from clarinet.utils.validation import validate_json_by_schema

        schema = {"type": "object", "properties": {"age": {"type": "integer"}}, "required": ["age"]}
        # Now raises the structured subclass with field-level errors.
        with pytest.raises(RecordDataValidationError) as exc_info:
            validate_json_by_schema({}, schema)
        assert exc_info.value.errors[0].code == "required"

    def test_validate_invalid_schema(self):
        from clarinet.exceptions.domain import ValidationError
        from clarinet.utils.validation import validate_json_by_schema

        bad_schema = {"type": "invalid_type_that_does_not_exist"}
        with pytest.raises(ValidationError, match="Invalid JSON schema"):
            validate_json_by_schema({"key": "value"}, bad_schema)


# ===================================================================
# Session utilities
# ===================================================================


class TestSessionUtils:
    """Tests for clarinet.utils.session."""

    @pytest_asyncio.fixture
    async def env(self, test_session):
        """Create a user and some sessions."""
        user = User(
            id=uuid4(),
            email="session_test@test.com",
            hashed_password=get_password_hash("pass"),
            is_active=True,
        )
        test_session.add(user)
        await test_session.commit()
        await test_session.refresh(user)

        # Create active token
        active_token = AccessToken(
            token=f"active_{uuid4().hex[:20]}",
            user_id=user.id,
            created_at=datetime.now(UTC),
            expires_at=datetime.now(UTC) + timedelta(hours=24),
            last_accessed=datetime.now(UTC),
        )
        test_session.add(active_token)

        # Create expired token
        expired_token = AccessToken(
            token=f"expired_{uuid4().hex[:20]}",
            user_id=user.id,
            created_at=datetime.now(UTC) - timedelta(days=2),
            expires_at=datetime.now(UTC) - timedelta(hours=1),
            last_accessed=datetime.now(UTC) - timedelta(days=1),
        )
        test_session.add(expired_token)
        await test_session.commit()

        return {
            "session": test_session,
            "user": user,
            "active_token": active_token,
            "expired_token": expired_token,
        }

    @pytest.mark.asyncio
    async def test_get_user_sessions(self, env):
        from clarinet.utils.session import get_user_sessions

        sessions = await get_user_sessions(env["session"], env["user"].id, active_only=False)
        assert len(sessions) == 2

    @pytest.mark.asyncio
    async def test_get_user_sessions_active_only(self, env):
        from clarinet.utils.session import get_user_sessions

        sessions = await get_user_sessions(env["session"], env["user"].id, active_only=True)
        assert len(sessions) == 1
        assert sessions[0].token == env["active_token"].token

    @pytest.mark.asyncio
    async def test_revoke_user_sessions(self, env):
        from clarinet.utils.session import revoke_user_sessions

        count = await revoke_user_sessions(env["session"], env["user"].id)
        assert count == 2

    @pytest.mark.asyncio
    async def test_revoke_except_current(self, env):
        from clarinet.utils.session import revoke_user_sessions

        active_tok = env["active_token"].token
        count = await revoke_user_sessions(env["session"], env["user"].id, except_token=active_tok)
        assert count == 1  # Only the expired one is revoked

    @pytest.mark.asyncio
    async def test_cleanup_expired_sessions(self, env):
        from clarinet.utils.session import cleanup_expired_sessions

        deleted = await cleanup_expired_sessions(env["session"])
        assert deleted >= 1

    @pytest.mark.asyncio
    async def test_validate_session_token(self, env):
        from clarinet.utils.session import validate_session_token

        result = await validate_session_token(env["session"], env["active_token"].token)
        assert result is not None

    @pytest.mark.asyncio
    async def test_validate_session_token_expired(self, env):
        from clarinet.utils.session import validate_session_token

        result = await validate_session_token(env["session"], env["expired_token"].token)
        assert result is None

    @pytest.mark.asyncio
    async def test_validate_session_token_ignore_expiry(self, env):
        from clarinet.utils.session import validate_session_token

        result = await validate_session_token(
            env["session"], env["expired_token"].token, check_expiry=False
        )
        assert result is not None

    @pytest.mark.asyncio
    async def test_extend_session(self, env):
        from clarinet.utils.session import extend_session

        original_expiry = env["active_token"].expires_at
        extended = await extend_session(
            env["session"], env["active_token"].token, extend_by_hours=48
        )
        assert extended is not None
        assert extended.expires_at > original_expiry

    @pytest.mark.asyncio
    async def test_extend_session_not_found(self, env):
        from clarinet.utils.session import extend_session

        result = await extend_session(env["session"], "nonexistent_token")
        assert result is None

    @pytest.mark.asyncio
    async def test_get_session_stats(self, env):
        from clarinet.utils.session import get_session_stats

        stats = await get_session_stats(env["session"])
        assert "total" in stats
        assert "active" in stats
        assert "expired" in stats
        assert stats["total"] >= 2


# ===================================================================
# Admin utilities
# ===================================================================


class TestAdminUtils:
    """Tests for clarinet.utils.admin."""

    @pytest_asyncio.fixture
    async def env(self, test_session):
        admin = User(
            id=uuid4(),
            email="admin_util@test.com",
            hashed_password=get_password_hash("adminpass"),
            is_active=True,
            is_superuser=True,
        )
        regular = User(
            id=uuid4(),
            email="regular_util@test.com",
            hashed_password=get_password_hash("regularpass"),
            is_active=True,
            is_superuser=False,
        )
        test_session.add_all([admin, regular])
        await test_session.commit()
        return {"session": test_session, "admin": admin, "regular": regular}

    @pytest.mark.asyncio
    async def test_list_admin_users(self, env):
        from clarinet.utils.admin import list_admin_users

        admins = await list_admin_users(env["session"])
        assert any(u.email == "admin_util@test.com" for u in admins)
        assert not any(u.email == "regular_util@test.com" for u in admins)

    @pytest_asyncio.fixture
    async def with_sessions(self, env, monkeypatch):
        """Route ``reset_user_password`` to ``test_session``; one live session per user."""
        from contextlib import asynccontextmanager

        from clarinet.utils import admin as admin_utils

        @asynccontextmanager
        async def _session_ctx():
            yield env["session"]

        monkeypatch.setattr(admin_utils.db_manager, "get_async_session_context", _session_ctx)
        for user in (env["admin"], env["regular"]):
            env["session"].add(
                AccessToken(
                    token=f"tok-651-{user.id}",
                    user_id=user.id,
                    expires_at=datetime.now(UTC) + timedelta(hours=1),
                )
            )
        await env["session"].commit()
        return env

    @pytest.mark.asyncio
    async def test_reset_user_password_revokes_sessions(self, with_sessions):
        """#651: the CLI reset must log out the target user's existing sessions."""
        from clarinet.utils.admin import reset_user_password
        from clarinet.utils.session import get_user_sessions

        env = with_sessions
        assert await reset_user_password("admin_util@test.com", "newadminpass")

        await env["session"].refresh(env["admin"])
        assert verify_password("newadminpass", env["admin"].hashed_password)
        assert await get_user_sessions(env["session"], env["admin"].id) == []
        assert len(await get_user_sessions(env["session"], env["regular"].id)) == 1

    @pytest.mark.asyncio
    async def test_reset_user_password_unknown_email_keeps_sessions(self, with_sessions):
        """An unknown target changes nothing, sessions included."""
        from clarinet.utils.admin import reset_user_password
        from clarinet.utils.session import get_user_sessions

        env = with_sessions
        assert not await reset_user_password("nobody@test.com", "newpassword")
        for user in (env["admin"], env["regular"]):
            assert len(await get_user_sessions(env["session"], user.id)) == 1

    @pytest.mark.asyncio
    async def test_reset_user_password_regular_user_revokes_their_sessions(self, with_sessions):
        """D15: a non-superuser target is reset too — and only their sessions go."""
        from clarinet.utils.admin import reset_user_password
        from clarinet.utils.session import get_user_sessions

        env = with_sessions
        assert await reset_user_password("regular_util@test.com", "newregularpass")

        await env["session"].refresh(env["regular"])
        assert verify_password("newregularpass", env["regular"].hashed_password)
        assert await get_user_sessions(env["session"], env["regular"].id) == []
        assert len(await get_user_sessions(env["session"], env["admin"].id)) == 1


# ===================================================================
# Migration template
# ===================================================================


class TestMigrationTemplate:
    """Tests for Alembic env.py template generation."""

    def test_env_py_delegates_to_run_env(self):
        from clarinet.utils.migrations import generate_alembic_env

        content = generate_alembic_env()
        assert "from clarinet.utils.migrations import run_env" in content
        assert content.rstrip().endswith("run_env()")

    def test_env_py_is_ascii(self):
        # init_alembic_in_project writes it with the platform default encoding.
        from clarinet.utils.migrations import generate_alembic_env

        assert generate_alembic_env().isascii()


# ===================================================================
# Markdown rendering
# ===================================================================


class TestMarkdownToSafeHtml:
    """Tests for ``clarinet.utils.markdown.markdown_to_safe_html`` cache."""

    def test_repeated_input_uses_cache(self):
        from clarinet.utils.markdown import markdown_to_safe_html

        markdown_to_safe_html.cache_clear()
        first = markdown_to_safe_html("**bold**")
        second = markdown_to_safe_html("**bold**")

        assert first == second
        assert "<strong>bold</strong>" in first

        info = markdown_to_safe_html.cache_info()
        assert info.hits >= 1
        assert info.misses == 1

    def test_distinct_inputs_miss_cache(self):
        from clarinet.utils.markdown import markdown_to_safe_html

        markdown_to_safe_html.cache_clear()
        markdown_to_safe_html("alpha")
        markdown_to_safe_html("beta")

        info = markdown_to_safe_html.cache_info()
        assert info.misses == 2
        assert info.hits == 0

    def test_none_and_empty_return_none(self):
        from clarinet.utils.markdown import markdown_to_safe_html

        assert markdown_to_safe_html(None) is None
        assert markdown_to_safe_html("") is None
