"""Regression tests for 422 exception-handler logging.

Each 422 handler in `clarinet/api/exception_handlers.py` must emit an ERROR
record with a traceback so blocking client failures (e.g. DICOMweb metadata
422 that prevents OHIF from opening a study) stay visible in clarinet.log.
A refactor that drops the log call would silently regress observability.
"""

import pytest
import pytest_asyncio
from fastapi import FastAPI
from httpx2 import ASGITransport, AsyncClient
from sqlalchemy.exc import ArgumentError, InvalidRequestError, StatementError

from clarinet.api.exception_handlers import setup_exception_handlers
from clarinet.exceptions.domain import SlicerError, ValidationError
from clarinet.utils.logger import logger


@pytest.fixture
def captured_records():
    records: list[dict] = []
    sink_id = logger.add(lambda msg: records.append(msg.record), level="DEBUG")
    yield records
    logger.remove(sink_id)


@pytest_asyncio.fixture
async def client():
    """Tiny FastAPI app with one trigger route per 422 handler."""
    app = FastAPI()
    setup_exception_handlers(app)

    @app.get("/trigger/validation")
    async def _validation() -> None:
        raise ValidationError("invalid payload")

    @app.get("/trigger/slicer")
    async def _slicer() -> None:
        raise SlicerError("slicer boom")

    @app.get("/trigger/overflow")
    async def _overflow() -> None:
        raise OverflowError("too big")

    @app.get("/trigger/value")
    async def _value() -> None:
        raise ValueError("bad value")

    @app.get("/trigger/argument")
    async def _argument() -> None:
        raise ArgumentError("ambiguous join")

    @app.get("/trigger/invalid_request")
    async def _invalid_request() -> None:
        raise InvalidRequestError("invalid request")

    @app.get("/trigger/statement")
    async def _statement() -> None:
        raise StatementError("bad statement", "SELECT 1", None, ValueError("orig"))

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest.mark.parametrize(
    ("route", "exc_label"),
    [
        ("/trigger/validation", "ValidationError"),
        ("/trigger/slicer", "SlicerError"),
        ("/trigger/overflow", "OverflowError"),
        ("/trigger/value", "ValueError"),
        ("/trigger/argument", "ArgumentError"),
        ("/trigger/invalid_request", "InvalidRequestError"),
        ("/trigger/statement", "StatementError"),
    ],
)
@pytest.mark.asyncio
async def test_422_handler_logs_error_with_traceback(
    client: AsyncClient,
    captured_records: list[dict],
    route: str,
    exc_label: str,
) -> None:
    response = await client.get(route)
    assert response.status_code == 422

    matches = [r for r in captured_records if f"422 {exc_label}" in r["message"]]
    assert len(matches) == 1, f"expected one ERROR log for {exc_label}, got {len(matches)}"

    record = matches[0]
    assert record["level"].name == "ERROR"
    # `logger.opt(exception=exc)` attaches the exception so the JSONL sink renders `.exc`
    assert record["exception"] is not None
    # Method + path must appear in the message so operators can grep by route
    assert f"GET {route}" in record["message"]


def test_no_deprecated_http_422_alias() -> None:
    """Guard against reintroducing starlette's deprecated 422 alias.

    ``HTTP_422_UNPROCESSABLE_ENTITY`` is deprecated in starlette >= 0.49 and
    will be removed in a future major — at which point every import site would
    crash. Clarinet must use ``HTTP_422_UNPROCESSABLE_CONTENT`` exclusively.
    """
    import warnings
    from pathlib import Path

    from starlette import status

    import clarinet

    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        assert status.HTTP_422_UNPROCESSABLE_CONTENT == 422

    offenders = [
        str(path)
        for path in Path(clarinet.__file__).parent.rglob("*.py")
        if "HTTP_422_UNPROCESSABLE_ENTITY" in path.read_text(encoding="utf-8")
    ]
    assert offenders == [], f"deprecated 422 alias still used in: {offenders}"


async def test_association_error_maps_to_409():
    """An unreachable PACS is a 409, as it was before the DIMSE core moved out.

    The client raises dimsechord's ``AssociationError`` now; the CONFLICT status
    the inline SCU used to raise itself is applied here instead, so the contract
    the routers and their callers see is unchanged.
    """
    from dimsechord import AssociationError

    app = FastAPI()
    setup_exception_handlers(app)

    @app.get("/trigger/pacs")
    async def _pacs() -> None:
        raise AssociationError("Failed to establish DICOM association")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        response = await ac.get("/trigger/pacs")

    assert response.status_code == 409
    assert "association" in response.json()["detail"].lower()
