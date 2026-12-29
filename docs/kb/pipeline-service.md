---
applies_to:
  - "clarinet/services/pipeline/**"
---

# Pipeline Service — Distributed Task Queue

Deep reference: [Pipeline task queue](./pipeline.md).

TaskIQ-based distributed task pipeline for long-running operations (GPU processing, DICOM chains, multi-step workflows).

## Architecture

The transport, per-queue brokers and chain advancement: [Pipeline task queue](./pipeline.md).

## Module Structure

| File | Purpose |
|------|---------|
| `__init__.py` | Public API: Pipeline, PipelineMessage, get_pipeline, get_broker_for, get_all_brokers, reset_brokers, etc. |
| `broker.py` | `get_broker_for(queue)` per-queue registry, `create_broker(queue)` factory, middlewares, result backend |
| `message.py` | PipelineMessage (Pydantic model) |
| `chain.py` | Pipeline chain builder DSL (step-by-step, task-bound queue routing) |
| `middleware.py` | RetryMiddleware, DLQPublisher, PipelineChainMiddleware, PipelineLoggingMiddleware, DeadLetterMiddleware, AuditMiddleware |
| `context.py` | TaskContext system: Files (sync), RecordQuery (async), build_task_context() |
| `sync_wrappers.py` | SyncRecordQuery, SyncPipelineClient, SyncTaskContext — sync wrappers for thread-based tasks |
| `task.py` | `pipeline_task()` decorator factory — auto client lifecycle + TaskContext, sync/async auto-detect |
| `worker.py` | get_worker_queues() auto-detect, run_worker() entry point |
| `rabbitmq_cleanup.py` | Test resource cleanup via Management HTTP API (queues/exchanges) |

## Usage

### Define a pipeline

```python
from clarinet.services.pipeline import Pipeline, PipelineMessage

# Step queues come from the tasks themselves (set via @pipeline_task(queue=...))
imaging_pipeline = (
    Pipeline("ct_segmentation").step(fetch_dicom).step(run_segmentation).step(generate_report)
)
```

The explicit-queue rule: [Chains](./pipeline.md#chains).

### Define a task

Decorator behaviour and the TaskContext contract: [Defining a task](./pipeline.md#defining-a-task):

```python
from clarinet.services.pipeline import pipeline_task, PipelineMessage, TaskContext
from clarinet.settings import settings


@pipeline_task(queue=settings.dicom_queue_name)
async def fetch_dicom(msg: PipelineMessage, ctx: TaskContext):
    path = ctx.files.resolve("dicom_source")
    # ... fetch DICOM data using ctx.client, ctx.records ...
    await ctx.client.update_record_data(msg.record_id, {"status": "fetched"})
```

The decorator also auto-registers the task in `_TASK_REGISTRY` (no manual `register_task()` needed).
Extra kwargs are forwarded to `broker.task()`.

```python
from clarinet.services.pipeline import pipeline_task, PipelineMessage, SyncTaskContext


@pipeline_task()
def my_cpu_bound_task(msg: PipelineMessage, ctx: SyncTaskContext) -> None:
    records = ctx.records.find("ct_seg", series_uid=msg.series_uid)
    ctx.client.submit_record_data(msg.record_id, {"done": True})
```

```python
@pipeline_task(auto_submit=True)
def compare_task(msg: PipelineMessage, ctx: SyncTaskContext) -> dict:
    return {"score": 0.95}  # auto-submitted
```

**Automatic file change detection**: after a successful run the wrapper takes a second full-registry `Files.checksums()` map and reports every file definition whose on-disk state changed — added, modified or removed — to `POST /patients/{id}/file-events`, which triggers RecordFlow file flows (e.g. `file(master_model).on_update().invalidate_all_records(...)`). Only files declared on the record type count: `Files.checksums()` iterates `record_type.file_registry` and `files.accessed` is not consulted, so a task that writes an undeclared file emits no event (#542) — declare it, as `intermediate` when the record does not otherwise own it (#544).

**Legacy pattern** — `@broker.task` still works for simple tasks that don't need TaskContext:

```python
broker = get_broker()


@broker.task
async def simple_task(msg: dict) -> dict:
    message = PipelineMessage.model_validate(msg)
    # ...
    return message.model_dump()
```

For standalone `@broker.task` tasks not added via `.step()`, call `register_task(simple_task)`
explicitly so `PipelineChainMiddleware` can dispatch them by name. Chain dispatch: [Chains](./pipeline.md#chains).

### Execute from RecordFlow

```python
record("ct_scan").on_status("finished").pipeline("ct_segmentation")
```

### Run a worker

```bash
uv run clarinet worker                        # auto-detect queues
uv run clarinet worker --queues default gpu   # explicit queues
uv run clarinet worker --workers 4            # parallel workers
uv run clarinet worker --dicom WORKER:4006    # with Storage SCP for C-MOVE
```

## Queue Routing

Queue naming and versioning: [Queues and brokers](./pipeline.md#queues-and-brokers).

The 12-hex `fingerprint` segment is `queue_version_segment()` (clarinet version + `plan/` content); the dead-letter queue is never versioned.

- Default queue: `settings.default_queue_name` (all workers)
- GPU queue: `settings.gpu_queue_name` (workers with `have_gpu=True`)
- DICOM queue: `settings.dicom_queue_name` (workers with `have_dicom=True`)
- Quarto queue: `settings.quarto_queue_name` (workers with `have_quarto=True` — need the quarto + jupyter toolchain; render data arrives via the API, no DB access)
- Per-queue broker registry: `get_broker_for(queue_name)` returns the cached broker (creates on first use).
  `get_broker()` is a backward-compat shim equivalent to `get_broker_for(settings.default_queue_name)`.
  `get_all_brokers()` returns the snapshot of all created brokers (used by API lifespan to start/stop them).
  `reset_brokers()` clears the registry — for tests.

## Chain Advancement (DB-backed)

`persist_definitions(repo)` (called by `sync_pipeline_definitions()` at startup and by `POST /api/pipelines/sync`) upserts each registered definition into the `pipeline_definition` table (model `clarinet/models/pipeline_definition.py`). Chain state and dispatch: [Chains](./pipeline.md#chains).


## Built-in Tasks

Located in `tasks/` — auto-imported when broker starts:
- `convert_series_to_nifti` (queue `settings.dicom_queue_name`) — downloads DICOM via C-GET, converts to NIfTI with correct affine/spacing. Requires `msg.series_uid`. Idempotent (skips if output exists). Raises on a short retrieve instead of converting a truncated series. Output: `VOLUME_NIFTI` FileDef, level=SERIES.
- `prefetch_dicom_web` (queue `settings.dicom_queue_name`) — prefetches a study into the DICOMweb disk cache via direct C-GET to `{storage_path}/dicomweb_cache/{study}/{series}/`. Requires `msg.study_uid`. Bypasses the API memory tier. Idempotent (skips series with valid disk cache or `dcm_anon/` copy). A short retrieve publishes only the series that arrived whole, then raises naming the rest; a series the PACS refuses outright (nothing arrived, every instance failed — a SOP class this side cannot store) is skipped with a warning once a per-series run sees it (needs C-FIND counts), while one that arrives partially every time spends the retries and lands in the DLQ. Payload knob: `skip_if_anon` (default `True`).

Task name collision: `register_task()` (`chain.py`) refuses a project task that shadows a built-in — identity check `existing is not task` → `PipelineConfigError`.

## Retry & DLQ

- **Retries enabled by default** via `RetryMiddleware` with `default_retry_label=True`
- `RetryMiddleware` sets `NoResultError` on retry; DeadLetterMiddleware skips those and only publishes real errors to DLQ

Retry counts, 4xx policy, DLQ publishing, `pipeline_ack_type` and middleware order: [Retry, DLQ and ordering](./pipeline.md#retry-dlq-and-ordering).

## Task Run Audit

Row lifecycle and status guards: [Run audit](./pipeline.md#run-audit).

- Rows live in the `pipeline_task_run` table (model `clarinet/models/pipeline_task_run.py`, PK = the TaskIQ `task_id`).
- Queue falls back to the broker's `queue_name` when the message has no `queue` label (first step, direct `kiq()`)
- Absent entity ids are written as NULL, never `''`: `pre_execute` normalizes the `PipelineMessage` required-`str` sentinel `""` (`or None`) and `PipelineTaskRunCreate` re-normalizes at the POST boundary
- `queue` is deliberately NOT normalized — workers legitimately send `""`, which is also why the schema must not inherit clarinet `BaseModel.empty_to_none`
- identifiers masked per record masking policy on the record-scoped `GET /api/records/{id}/runs`
- `AuditMiddleware.shutdown()` drains the pending writes.

## TaskContext System

The context contract (`files`, `records`, `client`, `msg`, `ctx.files_for(record)`): [Defining a task](./pipeline.md#defining-a-task).

Sync tasks get `SyncTaskContext` with sync wrappers.

`build_task_context(msg, client)` fallback: record_id → series_uid → study_uid → empty context.

## RecordFlow Integration

`PipelineAction` (`flow_action.py`) builds a `PipelineMessage` from the record context and calls `pipeline.run()`. Action models: [Actions](./recordflow.md#actions).

Settings, testing, and dependencies: `clarinet/docs/pipeline-ops.md` (read when editing pipeline files).
