"""
TaskIQ middlewares for pipeline chain advancement, logging, retry, and dead letter queue.

RetryMiddleware extends SmartRetryMiddleware to skip retries for business (4xx)
errors — only infrastructure failures (5xx, network) are retried.

DLQPublisher encapsulates a single AMQP connection to the dead letter queue.
Both DeadLetterMiddleware and PipelineChainMiddleware share one DLQPublisher
instance (composition), eliminating duplicate connection management.

PipelineChainMiddleware fetches pipeline definitions from the HTTP API
after each step and dispatches the next step in the pipeline.

PipelineLoggingMiddleware logs task lifecycle events.

DeadLetterMiddleware routes permanently failed tasks to the dead letter queue.

AuditMiddleware records every task execution to the pipeline_task_run table
via the HTTP API (fire-and-forget).
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, Any

from taskiq import TaskiqMiddleware
from taskiq.middlewares import SmartRetryMiddleware as _SmartRetryMiddleware

from clarinet.client import ClarinetAPIError, ClarinetClient
from clarinet.settings import settings
from clarinet.utils.logger import logger
from clarinet.utils.serialization import json_dumps_bytes

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from aio_pika.abc import AbstractChannel, AbstractRobustConnection
    from taskiq import TaskiqMessage, TaskiqResult

    from clarinet.models.pipeline_task_run import PipelineRunStatus


class DLQPublisher:
    """Shared AMQP publisher for the dead letter queue.

    Encapsulates a single ``connect_robust`` connection to the
    ``clarinet.dead_letter`` queue.  Pass one instance to both
    ``DeadLetterMiddleware`` and ``PipelineChainMiddleware`` so they
    share the same TCP connection and reconnection cycle.

    Lifecycle is owned by ``DeadLetterMiddleware``: it calls
    ``startup()`` / ``shutdown()`` during the TaskIQ middleware
    lifecycle.  ``DeadLetterMiddleware`` must be registered **before**
    ``PipelineChainMiddleware`` in the middleware list so the publisher
    is ready when the chain middleware needs it.

    ``connect_robust`` handles automatic reconnection and channel
    restoration — both middlewares benefit from the same event.

    Args:
        amqp_url: Optional AMQP URL override. Falls back to
            ``_build_amqp_url()`` when not provided (production default).
        queue_name: Optional queue name override. Falls back to
            ``settings.dlq_queue_name`` when not provided (production
            default).  Frozen after ``startup()`` — all subsequent
            ``publish()`` calls use the resolved name.
    """

    def __init__(self, amqp_url: str | None = None, queue_name: str | None = None) -> None:
        self._amqp_url = amqp_url
        self._queue_name = queue_name
        self._connection: AbstractRobustConnection | None = None
        self._channel: AbstractChannel | None = None

    async def startup(self) -> None:
        """Open a persistent AMQP connection and declare the DLQ.

        Idempotent: returns immediately if the channel is already open.
        """
        if self._channel is not None:
            return

        import aio_pika

        from .broker import _build_amqp_url

        url = self._amqp_url or _build_amqp_url()
        queue = self._queue_name or settings.dlq_queue_name
        self._queue_name = queue  # freeze resolved name
        self._connection = await aio_pika.connect_robust(url)
        self._channel = await self._connection.channel()
        await self._channel.declare_queue(queue, durable=True)

    async def shutdown(self) -> None:
        """Close the persistent AMQP connection."""
        if self._connection is not None:
            await self._connection.close()
            self._connection = None
            self._channel = None

    async def publish(self, payload: dict[str, Any]) -> None:
        """Serialize *payload* to JSON and publish to the DLQ.

        Logs an error and returns if the channel has not been
        initialized (i.e. ``startup()`` was never called).  Does **not**
        catch exceptions — callers wrap with context-specific messages.

        Args:
            payload: Dict to publish as a JSON message.
        """
        import aio_pika

        if self._channel is None or self._queue_name is None:
            logger.error("DLQ channel not initialized, cannot publish — was startup() called?")
            return

        await self._channel.default_exchange.publish(
            aio_pika.Message(
                body=json_dumps_bytes(payload, null_non_finite=True),
                content_type="application/json",
                delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
            ),
            routing_key=self._queue_name,
        )


class PipelineLoggingMiddleware(TaskiqMiddleware):
    """Logs task send/receive/complete events."""

    @staticmethod
    def _log_prefix(message: TaskiqMessage) -> str:
        pipeline_id = message.labels.get("pipeline_id", "")
        step_index = message.labels.get("step_index", "")
        return f"[pipeline={pipeline_id} step={step_index}] " if pipeline_id else ""

    async def pre_send(self, message: TaskiqMessage) -> TaskiqMessage:
        prefix = self._log_prefix(message)
        logger.debug(f"{prefix}Sending task '{message.task_name}' (id={message.task_id})")
        return message

    async def post_execute(self, message: TaskiqMessage, result: TaskiqResult[Any]) -> None:
        """Log after task execution completes.

        Args:
            message: The executed task message.
            result: The task execution result.
        """
        prefix = self._log_prefix(message)

        if result.is_err:
            error = result.error
            detail = getattr(error, "detail", None)
            detail_suffix = f" (detail: {detail})" if detail is not None else ""
            logger.error(
                f"{prefix}Task '{message.task_name}' (id={message.task_id}) "
                f"failed: {error}{detail_suffix}"
            )
        else:
            logger.info(
                f"{prefix}Task '{message.task_name}' (id={message.task_id}) "
                f"completed in {result.execution_time:.3f}s"
            )


class DeadLetterMiddleware(TaskiqMiddleware):
    """Routes permanently failed tasks to the dead letter queue.

    SmartRetryMiddleware sets result.error = NoResultError() when scheduling
    a retry. If post_execute sees a real error (not NoResultError), it means
    retries are exhausted or disabled — route to DLQ.

    This middleware owns the ``DLQPublisher`` lifecycle: it calls
    ``startup()`` and ``shutdown()`` on the shared publisher instance.

    Args:
        dlq: Shared DLQPublisher instance.
    """

    def __init__(self, dlq: DLQPublisher) -> None:
        super().__init__()
        self._dlq = dlq

    async def startup(self) -> None:
        await self._dlq.startup()

    async def shutdown(self) -> None:
        await self._dlq.shutdown()

    async def post_execute(self, message: TaskiqMessage, result: TaskiqResult[Any]) -> None:
        """Check if a failed task should be routed to the DLQ.

        Args:
            message: The executed task message.
            result: The task execution result.
        """
        if not result.is_err:
            return

        # SmartRetryMiddleware replaces error with NoResultError on retry
        from taskiq.exceptions import NoResultError

        if isinstance(result.error, NoResultError):
            return  # retry scheduled, skip DLQ

        await self._publish_to_dlq(message, result)

    async def _publish_to_dlq(self, message: TaskiqMessage, result: TaskiqResult[Any]) -> None:
        """Publish failed message to clarinet.dead_letter queue.

        Args:
            message: The failed task message.
            result: The task execution result with error.
        """
        try:
            error = result.error
            dlq_payload: dict[str, Any] = {
                "task_name": message.task_name,
                "task_id": message.task_id,
                "args": message.args,
                "kwargs": message.kwargs,
                "labels": message.labels,
                "error": str(error),
                "error_type": type(error).__name__ if error else None,
                "error_detail": getattr(error, "detail", None),
                "error_status_code": getattr(error, "status_code", None),
            }
            await self._dlq.publish(dlq_payload)
            logger.warning(
                f"Task '{message.task_name}' (id={message.task_id}) "
                f"sent to dead letter queue: {result.error}"
            )
        except Exception as e:
            logger.error(f"Failed to route task '{message.task_name}' to DLQ: {e}")


class RetryMiddleware(_SmartRetryMiddleware):
    """SmartRetryMiddleware that skips retries for business (4xx) errors.

    HTTP 4xx errors from ``ClarinetAPIError`` indicate a business-logic
    violation (e.g. 409 Conflict, 404 Not Found, 422 Validation Error)
    that will fail identically on every retry.  Retrying wastes time
    and delays DLQ routing.

    5xx errors (server/infrastructure failures) and non-HTTP exceptions
    (``ConnectionError``, ``TimeoutError``, etc.) are retried normally
    via the parent ``SmartRetryMiddleware``.
    """

    async def on_error(
        self,
        message: TaskiqMessage,
        result: TaskiqResult[Any],
        exception: BaseException,
    ) -> None:
        if isinstance(exception, ClarinetAPIError):
            code = exception.status_code
            if code is not None and 400 <= code < 500:
                logger.info(
                    f"Task '{message.task_name}' failed with HTTP {code} — "
                    f"skipping retry (business error): {exception}"
                )
                return
        await super().on_error(message, result, exception)


class AuditMiddleware(TaskiqMiddleware):
    """Records pipeline task lifecycle to the ``pipeline_task_run`` table via HTTP API.

    ``pre_execute`` posts a ``running`` row; ``post_execute`` patches the
    terminal status (``succeeded`` / ``failed`` / ``retrying``).  HTTP calls
    are fire-and-forget (``asyncio.create_task``) so the hot path never waits
    on the API; failures are logged and swallowed — audit must not break task
    execution.  Pending writes are drained in ``shutdown()``.

    Client lifecycle mirrors ``PipelineChainMiddleware`` (lazy init +
    ``_owns_client``): each per-queue broker gets its own middleware instance
    with its own client.

    Args:
        client: Optional pre-configured ClarinetClient. If not provided,
            one is created from settings on first use and closed on ``shutdown()``.
        queue_name: Queue of the broker this middleware is attached to.
            Used as a fallback when the message has no ``queue`` label
            (first pipeline step, direct ``kiq()``).
    """

    def __init__(self, client: ClarinetClient | None = None, queue_name: str | None = None) -> None:
        super().__init__()
        self._client = client
        self._owns_client = client is None
        self._queue_name = queue_name
        self._pending: set[asyncio.Task[None]] = set()
        # POST task per task_id — _patch awaits it so the terminal PATCH
        # never races ahead of the row insert (fast tasks would otherwise
        # 404 on PATCH and stay 'running' forever).
        self._start_tasks: dict[str, asyncio.Task[None]] = {}

    async def _ensure_client(self) -> ClarinetClient:
        """Lazily create the ClarinetClient with service token auth."""
        if self._client is not None:
            return self._client

        self._client = ClarinetClient(
            base_url=settings.effective_api_base_url,
            service_token=settings.effective_service_token,
            verify_ssl=settings.api_verify_ssl,
        )
        return self._client

    def _fire(self, coro: Coroutine[Any, Any, None]) -> asyncio.Task[None]:
        """Schedule *coro* fire-and-forget; hold a reference so GC can't drop it."""
        task = asyncio.create_task(coro)
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)
        return task

    async def shutdown(self) -> None:
        if self._pending:
            await asyncio.gather(*self._pending, return_exceptions=True)
        if self._owns_client and self._client is not None:
            await self._client.close()
            self._client = None

    async def pre_execute(self, message: TaskiqMessage) -> TaskiqMessage:
        # Capture timestamps and message fields synchronously — the deferred
        # coroutine may run arbitrarily later and must not skew them.
        started_at = datetime.now(UTC)
        task_id = message.task_id
        task_name = message.task_name
        labels = message.labels
        payload: dict[str, Any] = (
            message.args[0] if message.args and isinstance(message.args[0], dict) else {}
        )
        step_index_label = labels.get("step_index")
        try:
            step_index = int(step_index_label) if step_index_label is not None else None
        except (TypeError, ValueError):
            step_index = None

        async def _post() -> None:
            try:
                client = await self._ensure_client()
                await client.create_pipeline_run(
                    task_id=task_id,
                    task_name=task_name,
                    queue=str(labels.get("queue") or self._queue_name or ""),
                    pipeline_id=labels.get("pipeline_id"),
                    step_index=step_index,
                    record_id=payload.get("record_id"),
                    # '' is the PipelineMessage required-str sentinel (patient-less
                    # tasks, e.g. report renders) — write NULL, not '', or the
                    # patient FK rejects the row.
                    patient_id=payload.get("patient_id") or None,
                    study_uid=payload.get("study_uid") or None,
                    series_uid=payload.get("series_uid") or None,
                    started_at=started_at,
                )
            except Exception as e:
                logger.warning(f"AuditMiddleware: failed to record start of '{task_id}': {e}")

        start_task = self._fire(_post())
        self._start_tasks[task_id] = start_task
        start_task.add_done_callback(partial(self._pop_start_task, task_id))
        return message

    def _pop_start_task(self, task_id: str, task: asyncio.Task[None]) -> None:
        # Identity check: a retry reuses the task_id, so a stale done-callback
        # from attempt N must not evict attempt N+1's entry.
        if self._start_tasks.get(task_id) is task:
            self._start_tasks.pop(task_id, None)

    async def post_execute(self, message: TaskiqMessage, result: TaskiqResult[Any]) -> None:
        """Record the terminal status of a task execution.

        Args:
            message: The executed task message.
            result: The task execution result.
        """
        from taskiq.exceptions import NoResultError

        finished_at = datetime.now(UTC)
        task_id = message.task_id

        status: PipelineRunStatus
        error_status_code: int | None = None
        if not result.is_err:
            status = "succeeded"
            error_type = error_message = None
            return_value = result.return_value if isinstance(result.return_value, dict) else None
        elif isinstance(result.error, NoResultError):
            # SmartRetryMiddleware replaces error with NoResultError on retry
            status = "retrying"
            error_type = error_message = None
            return_value = None
        else:
            status = "failed"
            error = result.error
            error_type = type(error).__name__ if error else None
            error_message = str(error) if error else None
            # status_code is duck-typed off arbitrary exceptions — normalize
            # so a non-int value can't fail the Update payload validation.
            raw_code = getattr(error, "status_code", None)
            try:
                error_status_code = int(raw_code) if raw_code is not None else None
            except (TypeError, ValueError):
                error_status_code = None
            return_value = None

        execution_time = result.execution_time

        async def _patch() -> None:
            try:
                start_task = self._start_tasks.pop(task_id, None)
                if start_task is not None:
                    await start_task  # the row must exist before PATCH
                client = await self._ensure_client()
                await client.finish_pipeline_run(
                    task_id=task_id,
                    status=status,
                    finished_at=finished_at,
                    execution_time=execution_time,
                    error_type=error_type,
                    error_message=error_message,
                    error_status_code=error_status_code,
                    result=return_value,
                )
            except Exception as e:
                logger.warning(f"AuditMiddleware: failed to record finish of '{task_id}': {e}")

        self._fire(_patch())


class PipelineChainMiddleware(TaskiqMiddleware):
    """Advances pipeline chains after each step completes.

    Fetches the pipeline definition from the HTTP API using the ``pipeline_id``
    label, then dispatches the next step if the current step succeeded.

    If chain advancement fails for any reason, publishes a ``chain_failure``
    record to the dead letter queue so the failure is observable.

    Uses the shared ``DLQPublisher`` instance (whose lifecycle is managed
    by ``DeadLetterMiddleware``).

    Args:
        dlq: Shared DLQPublisher instance.
        client: Optional pre-configured ClarinetClient. If not provided,
            one is created from settings during ``startup()`` and closed on ``shutdown()``.
    """

    def __init__(self, dlq: DLQPublisher, client: ClarinetClient | None = None) -> None:
        super().__init__()
        self._dlq = dlq
        self._client = client
        self._owns_client = client is None

    async def _ensure_client(self) -> ClarinetClient:
        """Lazily create the ClarinetClient with service token auth."""
        if self._client is not None:
            return self._client

        client = ClarinetClient(
            base_url=settings.effective_api_base_url,
            service_token=settings.effective_service_token,
            verify_ssl=settings.api_verify_ssl,
        )

        self._client = client
        return self._client

    async def shutdown(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.close()
            self._client = None

    async def post_execute(self, message: TaskiqMessage, result: TaskiqResult[Any]) -> None:
        """After a step completes, dispatch the next step in the chain.

        Args:
            message: The completed task message.
            result: The task execution result.
        """
        pipeline_id = message.labels.get("pipeline_id")
        if not pipeline_id:
            return

        if result.is_err:
            from taskiq.exceptions import NoResultError

            if isinstance(result.error, NoResultError):
                return  # retry scheduled, don't stop chain

            logger.warning(
                f"Pipeline '{pipeline_id}' chain stopped at step "
                f"{message.labels.get('step_index', '?')} due to error"
            )
            return

        # Fetch pipeline definition from API
        steps = await self._fetch_pipeline_steps(message, pipeline_id)
        if steps is None:
            return

        current_index = int(message.labels.get("step_index", 0))
        next_index = current_index + 1

        if next_index >= len(steps):
            logger.info(f"Pipeline '{pipeline_id}' completed all {len(steps)} steps")
            return

        next_step = steps[next_index]
        await self._dispatch_next_step(
            message, pipeline_id, next_step, next_index, result.return_value
        )

    async def _publish_chain_failure_to_dlq(self, message: TaskiqMessage, reason: str) -> None:
        """Publish a chain_failure record to the dead letter queue.

        Called whenever chain advancement fails so the failure is observable
        without access to logs.

        Args:
            message: The task message that completed (whose chain advancement failed).
            reason: Human-readable description of what went wrong.
        """
        pipeline_id = message.labels.get("pipeline_id", "unknown")
        step_index = message.labels.get("step_index", "?")
        dlq_payload: dict[str, Any] = {
            "task_name": message.task_name,
            "task_id": message.task_id,
            "labels": message.labels,
            "error_type": "chain_failure",
            "error": reason,
        }
        try:
            await self._dlq.publish(dlq_payload)
            logger.error(
                f"Pipeline chain failure for '{pipeline_id}' step {step_index} → DLQ: {reason}"
            )
        except Exception as e:
            logger.error(f"Pipeline chain: failed to write chain_failure to DLQ: {e}")

    async def _fetch_pipeline_steps(
        self, message: TaskiqMessage, pipeline_id: str
    ) -> list[dict[str, str]] | None:
        """Fetch pipeline steps via ClarinetClient.

        Args:
            message: The current task message (used for DLQ context on failure).
            pipeline_id: Pipeline name to look up.

        Returns:
            List of step dicts, or None on failure.
        """
        client = await self._ensure_client()
        try:
            return await client.get_pipeline_definition(pipeline_id)
        except ClarinetAPIError as e:
            if e.status_code == 404:
                reason = f"Pipeline chain: definition '{pipeline_id}' not found (404)"
                logger.error(f"{reason} → DLQ")
            else:
                reason = f"Pipeline chain: failed to fetch '{pipeline_id}' [{e.status_code}]: {e}"
                logger.error(f"{reason} → DLQ")
            await self._publish_chain_failure_to_dlq(message, reason)
            return None
        except Exception as e:
            reason = f"Pipeline chain: unexpected error fetching '{pipeline_id}': {e}"
            logger.error(f"{reason} → DLQ")
            await self._publish_chain_failure_to_dlq(message, reason)
            return None

    async def _dispatch_next_step(
        self,
        message: TaskiqMessage,
        pipeline_id: str,
        next_step: dict[str, str],
        next_index: int,
        previous_result: Any,
    ) -> None:
        """Send the next step's task to the appropriate queue.

        Args:
            message: The current task message (used for DLQ context on failure).
            pipeline_id: Pipeline identifier.
            next_step: The next step definition (task_name, queue).
            next_index: Index of the next step.
            previous_result: Return value from the previous step.
        """
        from .chain import _TASK_REGISTRY

        task_name = next_step["task_name"]
        task_func = _TASK_REGISTRY.get(task_name)

        if task_func is None:
            reason = (
                f"Pipeline chain: task '{task_name}' not in registry for "
                f"'{pipeline_id}' step {next_index}"
            )
            logger.error(f"{reason} → DLQ")
            await self._publish_chain_failure_to_dlq(message, reason)
            return

        queue = next_step.get("queue", settings.default_queue_name)
        bound_queue = getattr(task_func, "_pipeline_queue", None)
        if bound_queue is not None and bound_queue != queue:
            reason = (
                f"Pipeline chain: definition expects task '{task_name}' on queue "
                f"'{queue}' but the registered task is bound to '{bound_queue}'. "
                f"The pipeline definition is out of sync with the task registration."
            )
            logger.error(f"{reason} → DLQ")
            await self._publish_chain_failure_to_dlq(message, reason)
            return

        # Labels are kept for observability — task_func is already bound to
        # the right broker, so routing happens automatically via kicker().
        next_labels: dict[str, str] = {
            "pipeline_id": pipeline_id,
            "step_index": str(next_index),
            "queue": queue,
        }

        # Prepare the message argument — pass the previous result through
        from .message import PipelineMessage

        if isinstance(previous_result, PipelineMessage):
            msg = previous_result.model_copy(
                update={"pipeline_id": pipeline_id, "step_index": next_index}
            )
        elif isinstance(previous_result, dict):
            msg = PipelineMessage.model_validate(previous_result).model_copy(
                update={"pipeline_id": pipeline_id, "step_index": next_index}
            )
        else:
            reason = (
                f"Pipeline chain: unexpected result type {type(previous_result).__name__} "
                f"at step {next_index - 1} of '{pipeline_id}'"
            )
            logger.error(f"{reason} → DLQ")
            await self._publish_chain_failure_to_dlq(message, reason)
            return

        try:
            await task_func.kicker().with_labels(**next_labels).kiq(msg.model_dump())
            logger.debug(
                f"Pipeline '{pipeline_id}' dispatched step {next_index} "
                f"('{task_name}') to queue '{queue}'"
            )
        except Exception as e:
            reason = (
                f"Pipeline chain: dispatch failed for '{pipeline_id}' "
                f"step {next_index} ('{task_name}'): {e}"
            )
            logger.error(f"{reason} → DLQ")
            await self._publish_chain_failure_to_dlq(message, reason)
