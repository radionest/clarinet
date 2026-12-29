"""RabbitMQ test-resource cleanup: the once-per-invocation sweep and the per-run teardown.

The sweep deletes every test-prefixed queue and exchange on the broker, so
where it runs is as important as what it deletes (#828); the session
finalizers delete one worker's own resources, by exact name (#834).
"""

import ast
import asyncio
import importlib
import inspect
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from urllib.parse import parse_qs

import httpx2
import pytest

from clarinet.services.pipeline import rabbitmq_cleanup
from tests import config as test_config
from tests import conftest
from tests.utils import rabbitmq as rabbitmq_utils

ROOT = Path(__file__).resolve().parents[1]
BASE_URL = "http://rabbitmq.test:15672"
AUTH = ("user", "pass")

# ─── cleanup_test_resources ──────────────────────────────────────────────────


def _mock_management_api(
    monkeypatch: pytest.MonkeyPatch,
    queues: list[dict[str, Any]],
    exchanges: list[str],
    missing: frozenset[str] = frozenset(),
) -> list[str]:
    """Serve the Management API from memory; return the log of deleted paths.

    Paths in *missing* answer 404, like a queue the run never declared.
    """
    deleted: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        path, _, query = request.url.raw_path.decode().partition("?")
        if request.method == "GET" and path == "/api/queues/%2F":
            columns = parse_qs(query)["columns"][0].split(",")
            return httpx2.Response(200, json=[{c: q[c] for c in columns} for q in queues])
        if request.method == "GET" and path == "/api/exchanges/%2F":
            return httpx2.Response(200, json=[{"name": name} for name in exchanges])
        assert request.method == "DELETE"
        deleted.append(path)
        return httpx2.Response(404 if path in missing else 204)

    client_cls = httpx2.AsyncClient
    monkeypatch.setattr(
        rabbitmq_cleanup.httpx2,
        "AsyncClient",
        lambda **kwargs: client_cls(transport=httpx2.MockTransport(handler), **kwargs),
    )
    return deleted


async def test_cleanup_deletes_only_test_prefixed_resources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Another project's queue or a production exchange on a shared broker must survive."""
    deleted = _mock_management_api(
        monkeypatch,
        queues=[
            {"name": "test_dlq_0b58adf2", "consumers": 0},
            {"name": "rtk_lung_seg.dead_letter", "consumers": 0},
        ],
        exchanges=["clarinet_test_0b58adf2", "clarinet", "amq.direct"],
    )

    result = await rabbitmq_cleanup.cleanup_test_resources(BASE_URL, AUTH)

    assert result == {"queues_deleted": 1, "exchanges_deleted": 1, "queues_in_use": 0}
    assert deleted == [
        "/api/queues/%2F/test_dlq_0b58adf2",
        "/api/exchanges/%2F/clarinet_test_0b58adf2",
    ]


async def test_cleanup_leaves_queues_with_live_consumers_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A live consumer belongs to a running process, not to a crashed run."""
    deleted = _mock_management_api(
        monkeypatch,
        queues=[
            {"name": "e2e_default_6bdcc2ff", "consumers": 1},
            {"name": "e2e_dlq_6bdcc2ff", "consumers": 0},
        ],
        exchanges=[],
    )

    result = await rabbitmq_cleanup.cleanup_test_resources(BASE_URL, AUTH)

    assert result == {"queues_deleted": 1, "exchanges_deleted": 0, "queues_in_use": 1}
    assert deleted == ["/api/queues/%2F/e2e_dlq_6bdcc2ff"]


async def test_cleanup_dry_run_deletes_nothing_and_counts_in_use(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deleted = _mock_management_api(
        monkeypatch,
        queues=[
            {"name": "test_gpu_0b58adf2", "consumers": 0},
            {"name": "test_dlq_0b58adf2", "consumers": 2},
        ],
        exchanges=["clarinet_test_0b58adf2"],
    )

    result = await rabbitmq_cleanup.cleanup_test_resources(BASE_URL, AUTH, dry_run=True)

    assert result == {
        "queues_deleted": 0,
        "exchanges_deleted": 0,
        "queues_found": 1,
        "exchanges_found": 1,
        "queues_in_use": 1,
    }
    assert deleted == []


# ─── pytest_configure: once, on the controller, before any worker ────────────


def _config(
    args: list[str] | None = None,
    *,
    cwd: Path = ROOT,
    worker: bool = False,
    collectonly: bool = False,
) -> SimpleNamespace:
    """Stand-in for pytest's ``Config`` carrying just what the sweep reads."""
    extra = {"workerinput": {"workerid": "gw3"}} if worker else {}
    return SimpleNamespace(
        args=args if args is not None else ["tests"],
        option=SimpleNamespace(collectonly=collectonly),
        invocation_params=SimpleNamespace(dir=cwd),
        rootpath=ROOT,
        **extra,
    )


@pytest.fixture
def sweep(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """Replace the broker-wide sweep; returns the mock to assert on."""
    mock = AsyncMock(return_value={"queues_deleted": 2, "exchanges_deleted": 1, "queues_in_use": 0})
    monkeypatch.setattr(rabbitmq_utils, "cleanup_test_resources", mock)
    return mock


def test_sweep_runs_on_the_controller(sweep: AsyncMock) -> None:
    conftest.pytest_configure(_config())

    sweep.assert_awaited_once_with(
        base_url=test_config.RABBITMQ_MANAGEMENT_URL, auth=test_config.RABBITMQ_MANAGEMENT_AUTH
    )


def test_sweep_never_runs_in_an_xdist_worker(sweep: AsyncMock) -> None:
    """``pytest_configure`` fires in every worker too; there it must be a no-op."""
    conftest.pytest_configure(_config(worker=True))

    sweep.assert_not_awaited()


def test_sweep_is_skipped_for_collect_only(sweep: AsyncMock) -> None:
    conftest.pytest_configure(_config(collectonly=True))

    sweep.assert_not_awaited()


@pytest.mark.parametrize(
    "args", [["tests/schema"], ["tests/migration"], ["tests/test_pipeline.py"], ["tests/unit"]]
)
def test_sweep_is_skipped_when_no_broker_suite_is_selected(
    sweep: AsyncMock, args: list[str]
) -> None:
    conftest.pytest_configure(_config(args))

    sweep.assert_not_awaited()


@pytest.mark.parametrize(
    ("cwd", "args"),
    [
        (ROOT, ["tests"]),
        (ROOT, ["tests/e2e/test_pipeline_workflow.py::TestPipelineTaskDispatch::test_dispatch"]),
        (ROOT, ["tests/integration/"]),
        (ROOT / "tests", ["e2e"]),
        (ROOT / "tests" / "integration", [str(ROOT / "tests" / "integration")]),
    ],
)
def test_sweep_runs_whenever_a_broker_suite_is_in_scope(
    sweep: AsyncMock, cwd: Path, args: list[str]
) -> None:
    conftest.pytest_configure(_config(args, cwd=cwd))

    sweep.assert_awaited_once()


def test_sweep_is_silent_when_the_broker_is_unreachable(sweep: AsyncMock) -> None:
    sweep.side_effect = httpx2.ConnectError("connection refused")

    conftest.pytest_configure(_config())

    sweep.assert_awaited_once()


def test_sweep_announces_what_it_removed(
    sweep: AsyncMock, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)

    conftest.pytest_configure(_config())

    assert "Cleaned orphaned RabbitMQ resources: 2 queues, 1 exchanges" in caplog.text


# ─── The sweep is reachable only from the top-level pytest_configure ─────────


def _callee(call: ast.Call) -> str:
    func = call.func
    if isinstance(func, ast.Name):
        return func.id
    return func.attr if isinstance(func, ast.Attribute) else ""


def test_sweep_is_reachable_only_from_the_top_level_pytest_configure() -> None:
    """Anywhere else it runs once per xdist worker (a fixture — the #828
    failure) or only when the selection descends into that suite (a suite
    conftest, which the controller otherwise never imports)."""
    sweep_names = {"cleanup_test_resources", "sweep_orphaned_test_resources"}
    top_level_hook = ROOT / "tests" / "conftest.py"
    offenders = [
        f"{path.relative_to(ROOT).as_posix()}:{node.lineno} in {func.name}"
        for path in sorted((ROOT / "tests").rglob("conftest.py"))
        for func in ast.parse(path.read_text(encoding="utf-8")).body
        if isinstance(func, ast.FunctionDef | ast.AsyncFunctionDef)
        if not (path == top_level_hook and func.name == "pytest_configure")
        for node in ast.walk(func)
        if isinstance(node, ast.Call) and _callee(node) in sweep_names
    ]

    assert offenders == []


# ─── Session finalizers: this worker's own resources, by exact name ─────────


@pytest.mark.parametrize(
    ("module_name", "finalizer_name"),
    [
        ("tests.e2e.conftest", "_delete_e2e_test_resources"),
        ("tests.integration.conftest", "_delete_test_resources"),
    ],
)
async def test_session_finalizer_deletes_every_run_resource_even_when_one_is_missing(
    monkeypatch: pytest.MonkeyPatch, module_name: str, finalizer_name: str
) -> None:
    """A queue the run never requested must not stop the teardown (#834).

    The old loop passively declared every name on one AMQP channel: the first
    missing queue closed it, and the DLQ, the delay queues and the exchange
    were left on the broker. A 404 from the Management API is only "nothing to
    delete", so the remaining names still go.
    """
    queues = {
        "default": "e2e_default_0b58adf2",
        "gpu": "e2e_gpu_0b58adf2",
        "dicom": "e2e_dicom_0b58adf2",
        "dlq": "e2e_dlq_0b58adf2",
    }
    exchange = "clarinet_e2e_0b58adf2"
    deleted = _mock_management_api(
        monkeypatch, queues=[], exchanges=[], missing={"/api/queues/%2F/e2e_gpu_0b58adf2"}
    )
    finalizer = inspect.unwrap(getattr(importlib.import_module(module_name), finalizer_name))

    teardown = finalizer(test_exchange=exchange, test_queues=queues)
    await anext(teardown)
    with pytest.raises(StopAsyncIteration):
        await anext(teardown)

    names = [f"{name}{suffix}" for name in queues.values() for suffix in ("", ".delay")]
    assert sorted(deleted) == sorted(
        [f"/api/queues/%2F/{name}" for name in names] + [f"/api/exchanges/%2F/{exchange}"]
    )


async def test_session_finalizer_is_silent_when_the_broker_is_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A dead broker at teardown must not turn a green session into an error."""

    def unreachable(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("connection refused")

    client_cls = httpx2.AsyncClient
    monkeypatch.setattr(
        rabbitmq_cleanup.httpx2,
        "AsyncClient",
        lambda **kwargs: client_cls(transport=httpx2.MockTransport(unreachable), **kwargs),
    )

    await rabbitmq_utils.delete_run_resources(["e2e_default_0b58adf2"], "clarinet_e2e_0b58adf2")


async def test_session_finalizer_continues_after_a_transport_error_on_one_resource(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A timeout deleting one queue must not skip the remaining queues or the exchange."""
    attempted: list[str] = []
    timed_out = "/api/queues/%2F/e2e_default_0b58adf2"

    def handler(request: httpx2.Request) -> httpx2.Response:
        path = request.url.raw_path.decode().partition("?")[0]
        attempted.append(path)
        if path == timed_out:
            raise httpx2.ReadTimeout("timed out", request=request)
        return httpx2.Response(204)

    client_cls = httpx2.AsyncClient
    monkeypatch.setattr(
        rabbitmq_utils.httpx2,
        "AsyncClient",
        lambda **kwargs: client_cls(transport=httpx2.MockTransport(handler), **kwargs),
    )

    await rabbitmq_utils.delete_run_resources(["e2e_default_0b58adf2"], "clarinet_e2e_0b58adf2")

    assert sorted(attempted) == sorted(
        [
            "/api/queues/%2F/e2e_default_0b58adf2",
            "/api/queues/%2F/e2e_default_0b58adf2.delay",
            "/api/exchanges/%2F/clarinet_e2e_0b58adf2",
        ]
    )


async def test_delete_run_resources_overlaps_in_flight_requests(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """All deletes must overlap so N dead-broker connects cost one timeout, not N."""
    expected = 3  # one queue + its .delay twin + the exchange
    arrived = 0
    all_arrived = asyncio.Event()

    async def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal arrived
        arrived += 1
        if arrived == expected:
            all_arrived.set()
        await asyncio.wait_for(all_arrived.wait(), timeout=2)
        return httpx2.Response(204)

    client_cls = httpx2.AsyncClient
    monkeypatch.setattr(
        rabbitmq_utils.httpx2,
        "AsyncClient",
        lambda **kwargs: client_cls(transport=httpx2.MockTransport(handler), **kwargs),
    )

    await rabbitmq_utils.delete_run_resources(["e2e_default_0b58adf2"], "clarinet_e2e_0b58adf2")

    assert arrived == expected
