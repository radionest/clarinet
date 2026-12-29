"""Regression tests for unauthenticated attack surfaces and API bounds.

- ``/ohif/*`` static serving escaped its directory via ``..`` segments
- CORS reflected any origin with credentials allowed
- ``POST /api/pipelines/sync`` wrote to the DB without authentication
- int32 ``record_id`` bounds must reach OpenAPI so clients and schemathesis do
  not send values PostgreSQL ``int4`` columns reject
"""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from clarinet.api.app import app, create_app
from clarinet.settings import Settings, settings
from tests.conftest import create_authenticated_client, create_mock_superuser
from tests.utils.urls import (
    ADMIN_RECORD_OUTPUT_FILES,
    ADMIN_RECORD_STATUS,
    ADMIN_RECORD_USER,
    ADMIN_RECORDS,
    HEALTH,
    PIPELINE_RUNS,
    PIPELINES_SYNC,
    RECORDS_BASE,
    RECORDS_BULK_STATUS,
    WORKFLOW_GRAPH,
)

EVIL_ORIGIN = "https://evil.example"
UI_ORIGIN = "https://ui.example"


@pytest.fixture
def ohif_client(tmp_path, monkeypatch) -> TestClient:
    """App serving OHIF from ``tmp_path/storage/ohif`` with a secret one level up."""
    ohif = tmp_path / "storage" / "ohif"
    ohif.mkdir(parents=True)
    (ohif / "index.html").write_text("ohif index")
    (ohif / "asset.js").write_text("ohif asset")
    (tmp_path / "storage" / "secret.txt").write_text("PATIENT-SECRET")
    monkeypatch.setattr(type(settings), "ohif_path", property(lambda _self: ohif))
    monkeypatch.setattr(settings, "ohif_enabled", True)
    return TestClient(create_app(root_path=""))


def test_ohif_serves_files_inside_its_directory(ohif_client):
    assert ohif_client.get("/ohif/asset.js").text == "ohif asset"


# httpx2 normalizes a literal "..", so the dots are percent-encoded; the ASGI
# server decodes them before routing, exactly like a raw client request.
@pytest.mark.parametrize("path", ["/ohif/%2e%2e/secret.txt", "/ohif/..%2fsecret.txt"])
def test_ohif_does_not_serve_files_outside_its_directory(ohif_client, path):
    response = ohif_client.get(path)

    assert "PATIENT-SECRET" not in response.text


def test_ohif_does_not_serve_an_absolute_path_remainder(ohif_client, tmp_path):
    # "/ohif//abs/path": pathlib discards the base when joining an absolute path.
    secret = tmp_path / "storage" / "secret.txt"

    response = ohif_client.get(f"/ohif/{secret}")

    assert "PATIENT-SECRET" not in response.text


def test_ohif_nul_byte_is_a_miss_not_an_error(ohif_client):
    # Path.resolve() raises ValueError on an embedded NUL; unguarded, that is a
    # 422 plus a full traceback in the log for every anonymous request.
    response = ohif_client.get("/ohif/%00")

    assert response.status_code == 200
    assert response.text == "ohif index"


def test_cors_does_not_reflect_arbitrary_origins():
    client = TestClient(create_app(root_path=""))

    response = client.get(HEALTH, headers={"Origin": EVIL_ORIGIN, "Cookie": "clarinet_session=x"})

    assert "access-control-allow-origin" not in response.headers


def test_cors_allows_configured_origin_with_credentials(monkeypatch):
    monkeypatch.setattr(settings, "cors_origins", [UI_ORIGIN])
    client = TestClient(create_app(root_path=""))

    allowed = client.get(HEALTH, headers={"Origin": UI_ORIGIN})
    denied = client.get(HEALTH, headers={"Origin": EVIL_ORIGIN})

    assert allowed.headers["access-control-allow-origin"] == UI_ORIGIN
    assert allowed.headers["access-control-allow-credentials"] == "true"
    assert "access-control-allow-origin" not in denied.headers


# "*" plus credentials makes Starlette echo any Origin back - the original hole.
# "null" is what sandboxed iframes and data: documents send, so allowing it with
# credentials admits any page that can wrap itself in one.
# Via env: Settings ignores constructor kwargs (settings_customise_sources).
@pytest.mark.parametrize("origin", ["*", "null"])
def test_cors_unsafe_origin_is_rejected(monkeypatch, origin):
    monkeypatch.setenv("CLARINET_CORS_ORIGINS", f'["{origin}"]')

    with pytest.raises(ValidationError):
        Settings()


@pytest.mark.asyncio
async def test_pipeline_sync_requires_authentication(unauthenticated_client):
    response = await unauthenticated_client.post(PIPELINES_SYNC)

    assert response.status_code == 401


@pytest.mark.asyncio
async def test_pipeline_sync_requires_admin(test_session, test_settings):
    # Pins AdminUserDep: with only "authenticated" required this would be 200.
    user = await create_mock_superuser(test_session, email="plain@test.com")
    user.is_superuser = False

    async for client in create_authenticated_client(user, test_session, test_settings):
        response = await client.post(PIPELINES_SYNC)

    assert response.status_code == 403


def _assert_int32_bounds(schema: dict[str, Any]) -> None:
    if "anyOf" in schema:
        schema = next(s for s in schema["anyOf"] if s.get("type") == "integer")
    assert schema["exclusiveMinimum"] == 0
    assert schema["maximum"] == 2**31 - 1


@pytest.mark.parametrize(
    ("method", "path", "location"),
    [
        ("get", PIPELINE_RUNS, "query"),
        ("get", WORKFLOW_GRAPH, "query"),
        ("patch", f"{ADMIN_RECORDS}/{{record_id}}/assign", "path"),
        ("patch", f"{ADMIN_RECORD_STATUS}/{{record_id}}/status", "path"),
        ("delete", f"{ADMIN_RECORD_USER}/{{record_id}}/user", "path"),
        ("delete", f"{ADMIN_RECORDS}/{{record_id}}", "path"),
        ("delete", f"{ADMIN_RECORD_OUTPUT_FILES}/{{record_id}}/output-files", "path"),
        ("get", f"{RECORDS_BASE}/{{record_id}}/output-files/{{file_name}}", "path"),
        ("patch", f"{RECORDS_BASE}/{{record_id}}", "path"),
        ("patch", f"{RECORDS_BASE}/{{record_id}}/status", "path"),
    ],
)
def test_record_id_parameter_openapi_bounds(method: str, path: str, location: str):
    operation = app.openapi()["paths"][path][method]
    params = [
        p
        for p in operation.get("parameters", [])
        if p["name"] == "record_id" and p["in"] == location
    ]
    assert len(params) == 1, f"{method.upper()} {path} lacks a single {location} record_id param"
    _assert_int32_bounds(params[0]["schema"])


def test_record_id_body_openapi_bounds():
    spec = app.openapi()
    bulk = spec["paths"][RECORDS_BULK_STATUS]["patch"]["requestBody"]["content"][
        "application/json"
    ]["schema"]
    _assert_int32_bounds(bulk["items"])

    for model in ("DryRunRequest", "DispatchDryRunRequest"):
        _assert_int32_bounds(spec["components"]["schemas"][model]["properties"]["record_id"])
