"""The request session ends with the path operation function (#673).

``SessionDep`` is the single declaration of the per-request session and carries
``scope="function"``: FastAPI commits and closes it when the handler returns, before
the response is sent. These tests pin that contract — the declaration itself, the
absence of a second one, and what the lifetime means for a client and for the
background tasks ``routers/record.py`` schedules.
"""

import ast
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI, Request

import clarinet
from clarinet.api import dependencies as deps
from clarinet.config.toml_exporter import export_record_type_to_toml
from clarinet.models.auth import AccessToken
from clarinet.models.record import RecordTypeCreate
from clarinet.repositories.file_definition_repository import FileDefinitionRepository
from clarinet.repositories.record_type_repository import RecordTypeRepository
from clarinet.services.record_type_service import RecordTypeService
from clarinet.utils.database import get_async_session
from tests.utils.asgi_probe import Stream, use_pool


def test_session_dependency_is_declared_once_with_function_scope():
    dependant = deps.SessionDep.__metadata__[0]
    assert dependant.dependency is get_async_session
    assert dependant.scope == "function"


def _direct_session_depends() -> list[tuple[str, int]]:
    """Every ``Depends(get_async_session)`` call in ``clarinet/`` as (path, line)."""
    root = Path(clarinet.__file__).parent
    hits: list[tuple[str, int]] = []
    for path in sorted(root.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "Depends"
                and node.args
            ):
                continue
            arg = node.args[0]
            bare = isinstance(arg, ast.Name) and arg.id == "get_async_session"
            via_manager = (
                isinstance(arg, ast.Attribute)
                and arg.attr == "get_async_session"
                and isinstance(arg.value, ast.Name)
                and arg.value.id == "db_manager"
            )
            if bare or via_manager:
                hits.append((path.relative_to(root).as_posix(), node.lineno))
    return hits


def test_no_second_declaration_of_the_session_dependency():
    """A declaration under another scope widens the lifetime for every route using both."""
    assert [hit for hit in _direct_session_depends() if hit[0] != "utils/database.py"] == []


@pytest.mark.asyncio
async def test_commit_failure_at_the_end_of_a_request_is_an_error_response(tmp_path, monkeypatch):
    engine = await use_pool(tmp_path, monkeypatch, size=2)

    async def handler(request: Request, session: deps.SessionDep) -> dict:
        now = datetime.now(UTC)
        # Never flushed by the handler: the foreign-key violation surfaces only when
        # the dependency commits after the handler returns.
        session.add(
            AccessToken(
                token=f"orphan-{uuid4().hex[:6]}",
                user_id=uuid4(),
                expires_at=now + timedelta(hours=1),
                last_accessed=now,
            )
        )
        return {"ok": True}

    app = FastAPI()
    app.get("/x")(handler)
    stream = Stream(app, "/x")
    try:
        body = await stream.read()
        error = await stream.settle()
        assert stream.status == 500, f"status={stream.status} body={body!r} error={error}"
        assert error is not None and "IntegrityError" in error
    finally:
        await stream.disconnect()
        await engine.dispose()


@pytest.mark.asyncio
async def test_record_type_background_export_needs_only_loaded_state(fresh_session, tmp_path):
    """Regression control: ``routers/record.py`` hands the ORM result to BackgroundTasks,
    which run after the request session is closed."""
    suffix = uuid4().hex[:6]
    service = RecordTypeService(
        RecordTypeRepository(fresh_session), FileDefinitionRepository(fresh_session), fresh_session
    )
    result = await service.create_record_type(
        RecordTypeCreate(
            name=f"bg-export-{suffix}",
            label="BG",
            level="SERIES",
            file_registry=[
                {
                    "name": f"volume_{suffix}",
                    "pattern": f"volume_{suffix}.nii.gz",
                    "role": "input",
                    "required": True,
                },
                {
                    "name": f"seg_{suffix}",
                    "pattern": f"seg_{suffix}_{{id}}.nrrd",
                    "role": "output",
                    "required": True,
                    "description": "lesion mask",
                    "level": "SERIES",
                },
            ],
        ),
        True,
    )
    assert len(result.file_links) == 2  # the exporter reads file_registry, built from this relation

    await fresh_session.commit()
    await fresh_session.close()  # what scope="function" does before BackgroundTasks run

    assert (
        await export_record_type_to_toml(result, tmp_path) == tmp_path / f"bg-export-{suffix}.toml"
    )
