"""Shared RabbitMQ helpers for the pipeline tests against a live broker."""

import asyncio
import contextlib
import os
import socket
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import quote

import httpx2
import pytest

from clarinet.services.pipeline.rabbitmq_cleanup import cleanup_test_resources
from clarinet.utils.logger import logger
from tests.config import (
    RABBITMQ_HOST,
    RABBITMQ_MANAGEMENT_AUTH,
    RABBITMQ_MANAGEMENT_URL,
    RABBITMQ_PORT,
)

# Suites whose tests declare queues and exchanges on the broker. The leftover
# sweep runs only when the selection covers one of them or a parent of one.
BROKER_SUITES = ("tests/e2e", "tests/integration")


def skip_unless_rabbitmq_reachable() -> None:
    """Skip when no broker listens; fail instead under ``CLARINET_TEST_REQUIRE_RABBITMQ=1``.

    ``make test-all-stages`` sets the switch wherever it points the tests at its
    own VM broker (``scripts/vm-test-env.sh``): an unreachable broker there is a
    broken stage, and a skip would let it finish green without the pipeline tests.
    The failure carries no traceback: it repeats for every pipeline test, and the
    chained socket error adds nothing but the stdlib source of ``create_connection``.
    """
    try:
        socket.create_connection((RABBITMQ_HOST, RABBITMQ_PORT), timeout=3).close()
    except OSError as e:
        reason = f"RabbitMQ not reachable at {RABBITMQ_HOST}:{RABBITMQ_PORT}"
        if os.environ.get("CLARINET_TEST_REQUIRE_RABBITMQ") == "1":
            pytest.fail(f"{reason} ({e}) but CLARINET_TEST_REQUIRE_RABBITMQ=1", pytrace=False)
        pytest.skip(reason)


def sweep_orphaned_test_resources(config: pytest.Config) -> None:
    """Delete test queues/exchanges left behind by crashed runs, once per invocation.

    Called from ``pytest_configure`` in ``tests/conftest.py``: the xdist
    controller runs it before it spawns any worker, so every worker starts on
    a clean broker. Never call it from a fixture or a worker — a session
    fixture runs once per xdist worker, and a worker that enters the suite
    late deletes the exchanges its siblings are publishing to (#828).

    Silent when RabbitMQ is unreachable: there is nothing to sweep.
    """
    if hasattr(config, "workerinput") or config.option.collectonly:
        return
    if not _selection_covers_broker_suite(config):
        return
    try:
        result = asyncio.run(
            cleanup_test_resources(base_url=RABBITMQ_MANAGEMENT_URL, auth=RABBITMQ_MANAGEMENT_AUTH)
        )
    except Exception:
        return  # Broker unreachable — skip cleanup
    if result["queues_deleted"] or result["exchanges_deleted"]:
        queues, exchanges = result["queues_deleted"], result["exchanges_deleted"]
        logger.info(f"Cleaned orphaned RabbitMQ resources: {queues} queues, {exchanges} exchanges")


async def delete_run_resources(queue_names: Iterable[str], exchange_name: str) -> None:
    """Delete this worker's own test queues (with their ``.delay`` twins) and exchange.

    The session-finalizer counterpart of the sweep: exact names only, so a
    worker never touches a sibling's resources (#828). It goes through the
    Management HTTP API, where a 404 only means "nothing to delete". Over AMQP
    the old loop passively declared each name and called ``Queue.delete()`` on
    one shared channel: a queue that still held messages (aio-pika deletes only
    empty, unused queues) or one the run never requested closed the channel,
    and everything after it stayed on the broker (#834).

    Silent when RabbitMQ is unreachable: a dead broker has nothing to delete.
    Deletes run concurrently via ``asyncio.gather`` and each suppresses
    ``httpx2.TransportError`` so one slow or dropped request neither skips nor
    serially delays the rest. Concurrency matters on Windows CI unit runs
    (no broker listening): one dead ``localhost`` connect takes ~4 s there,
    so 9 sequential connects exceed pytest's 30 s timeout during session
    teardown and get workers killed, whereas 9 parallel ones take ~4 s total.
    """
    queues = [f"{name}{suffix}" for name in queue_names for suffix in ("", ".delay")]
    targets = [
        (kind, name)
        for kind, names in (("queues", queues), ("exchanges", (exchange_name,)))
        for name in names
    ]

    async def _delete_one(client: httpx2.AsyncClient, kind: str, name: str) -> None:
        path = f"/api/{kind}/%2F/{quote(name, safe='')}"
        with contextlib.suppress(httpx2.TransportError):
            await client.delete(f"{RABBITMQ_MANAGEMENT_URL}{path}")

    async with httpx2.AsyncClient(auth=RABBITMQ_MANAGEMENT_AUTH, timeout=5) as client:
        await asyncio.gather(*(_delete_one(client, kind, name) for kind, name in targets))


def _selection_covers_broker_suite(config: pytest.Config) -> bool:
    """True when a selected path is inside a broker suite or contains one.

    ``config.args`` is pytest's own selection — explicit paths, else the
    ``testpaths`` ini value, else the invocation directory — resolved relative
    to the invocation directory; node ids carry a ``::``-separated part that
    is dropped.
    """
    cwd = config.invocation_params.dir
    suites = [(config.rootpath / suite).resolve() for suite in BROKER_SUITES]
    return any(
        _overlaps((cwd / arg.partition("::")[0]).resolve(), suite)
        for arg in config.args
        for suite in suites
    )


def _overlaps(selected: Path, suite: Path) -> bool:
    return selected.is_relative_to(suite) or suite.is_relative_to(selected)
