---
paths:
  - "clarinet/services/pipeline/**"
  - "tests/**/*pipeline*"
---

# Pipeline — Settings & Testing Reference

## Settings

| Setting | Default | Description |
|---|---|---|
| `pipeline_enabled` (bool) | — | Enable broker in app lifespan |
| `pipeline_result_backend_url` (str \| None) | — | Redis URL; if set, attaches `RedisAsyncResultBackend` enabling `task.wait_result()` |
| `pipeline_worker_prefetch` (int) | — | Max tasks per worker |
| `pipeline_default_timeout` (int) | — | Task timeout in seconds |
| `pipeline_retry_count` (int) | 3 | Max retries for failed tasks (only infrastructure errors — 4xx are never retried) |
| `pipeline_retry_delay` (int) | 5 | Initial retry delay in seconds |
| `pipeline_retry_max_delay` (int) | 120 | Max retry delay with exponential backoff |
| `pipeline_ack_type` (AcknowledgeType) | `when_executed` | `when_received` \| `when_executed` \| `when_saved` |
| `pipeline_version_check_enabled` (bool) | True | Embed a version fingerprint (clarinet version + `plan/` hash) into queue names so stale workers listen on dead queues; also enables the worker startup fingerprint diagnostic. Off = legacy un-versioned queue names |
| `PYTEST_WORKERS` (env, Makefile) | 10 | Max xdist workers; override: `PYTEST_WORKERS=4 make test-fast` |

## Testing

Use `InMemoryBroker` for unit tests:
```python
from clarinet.services.pipeline import get_test_broker

broker = get_test_broker()
```

Unit tests: `tests/test_pipeline.py`, `tests/test_pipeline_context.py`

Integration tests: `tests/integration/test_pipeline_integration.py` (real RabbitMQ at `CLARINET_TEST_RABBITMQ_*`, default localhost — see `tests/config.py`)
- `pytest.mark.pipeline` marker — auto-skips when RabbitMQ unreachable (fails instead under `CLARINET_TEST_REQUIRE_RABBITMQ=1`); a reachable broker that rejects the login fails with `ACCESS_REFUSED`, not a skip
- `make test-all-stages` points them at its VM broker (`scripts/vm-test-env.sh`), overriding any `CLARINET_TEST_RABBITMQ_*`
- Run: `uv run pytest -m pipeline -v` or `make test-integration`
- Fixtures in `tests/integration/conftest.py`: `pipeline_broker_factory`, `_check_rabbitmq`, `_purge_test_queues`
- Test queues created with `x-expires: 3600000` (1h) — auto-deleted by RabbitMQ if abandoned
- Pre-session orphan cleanup runs once per invocation on the xdist controller: `pytest_configure` in `tests/conftest.py` → `sweep_orphaned_test_resources` (`tests/utils/rabbitmq.py`) deletes leftover test resources via the Management HTTP API before any worker starts (only when `tests/e2e`/`tests/integration` are in scope). Never sweep broker-wide from a fixture — under xdist it runs in every worker and a late worker deletes the exchanges its siblings are publishing to (#828); workers delete only their own `<run_id>` resources, by exact name
- Session finalizers (`_delete_e2e_test_resources`, `_delete_test_resources`) do that per-worker half through `delete_run_resources` in the same module — the Management HTTP API again, exact names only: over AMQP the first missing or non-empty queue closed the shared channel and every name after it stayed on the broker (#834)
- The sweep and `clarinet rabbitmq clean` skip queues with live consumers
- CLI: `uv run clarinet rabbitmq clean` / `--dry-run` / `uv run clarinet rabbitmq status`
- Makefile: `make clean-rabbitmq`

## Dependencies

Optional group `pipeline` in `pyproject.toml`:
- `taskiq>=0.11.0`
- `taskiq-aio-pika>=0.4.0`
- `taskiq-redis>=1.0.0`

## Queue Namespacing

Queue names are derived from `settings.pipeline_task_namespace` (which is normalized
from `settings.project_name`) plus, by default, a 12-hex version fingerprint of the
clarinet version and `plan/` content (`queue_version_segment()`), so workers on stale
code listen on a different queue. `pipeline_version_check_enabled=false` drops the
fingerprint segment; the dead-letter queue is never versioned:

| Setting property | Default (`project_name="Clarinet"`) | Custom (`project_name="Acme"`) |
|---|---|---|
| `settings.default_queue_name` | `clarinet.<12-hex>.default` | `acme.<12-hex>.default` |
| `settings.gpu_queue_name` | `clarinet.<12-hex>.gpu` | `acme.<12-hex>.gpu` |
| `settings.dicom_queue_name` | `clarinet.<12-hex>.dicom` | `acme.<12-hex>.dicom` |
| `settings.quarto_queue_name` | `clarinet.<12-hex>.quarto` | `acme.<12-hex>.quarto` |
| `settings.dlq_queue_name` | `clarinet.dead_letter` | `acme.dead_letter` |

Tasks should use these properties (`settings.dicom_queue_name`) instead of hard-coded
strings (`"clarinet.dicom"`) — otherwise multi-project deployments collide on the same
RabbitMQ queue.

`routing_key = full queue name` — guarantees no cross-project collisions on a shared
exchange.  Each queue gets its own broker via `get_broker_for(queue_name)`; tasks are
bound to their broker at decoration time, so `task.kicker().kiq()` always publishes to
the right queue.

## Anonymized UID contract

Storage-path rendering lives in `clarinet/files/` — one template engine
(`_storage.render_all_levels`, surfaced as `Files.working_dirs(...)`)
feeds the writer (`AnonymizationService`), every reader (`DicomWebCache`,
`prefetch_dicom_web`), CLI `anon migrate-paths`, plus the pipeline's
`ctx.files` (`Files(record)` from `build_task_context`). One rendering
point means a custom `disk_path_template` produces the same path everywhere.

`Files(record)` refuses to render a path against a raw UID. When
`anon_uid` / `anon_id` is missing it raises `AnonPathError` (re-exported
from `clarinet.exceptions`). The `RetryMiddleware` 4xx skip only fires for
`ClarinetAPIError`, so an `AnonPathError` from a worker is retried
`pipeline_retry_count` times with exponential backoff before
`DeadLetterMiddleware` routes it to the DLQ — usually the right shape,
since the race window closes once the anonymization run finishes.

This is desirable: an asymmetric anonymization run (PR #250) can flip a
study from non-anon → anon mid-pipeline, and silently falling back to the
raw UID made downstream tasks load files the writer no longer produces
under that identifier. If the task genuinely needs to address the
unanonymized layout — e.g. a UX-side preview generator — opt in explicitly
with `Files(record, fallback=True)` or `Files.for_reader(record)`.

`RecordRead` carries no `working_folder` field — path resolution lives
in `Files`. Pipeline tasks reach the same path via `ctx.files` (already
`Files(record)` wired by `build_task_context`); user-facing routers
compose paths through `Files(record)` and serve `null` on `AnonPathError`.

`Files.working_dirs(patient=..., study=..., series=...)` is the stateless
all-levels renderer used by the writer and CLI. For fallback semantics in
reader-side tasks use `Files(record, fallback=True)`.

## Built-in Tasks

Registered in `clarinet/services/pipeline/tasks/` and `clarinet/services/dicom/pipeline.py` — imported at broker startup.
- `convert_series_to_nifti` — C-GET DICOM series → NIfTI conversion. Queue: `settings.dicom_queue_name`. Requires `msg.series_uid`. Idempotent (skips if `volume.nii.gz` exists). Raises on a short retrieve instead of converting a truncated series. Output: `VOLUME_NIFTI` FileDef (level=SERIES).
- `prefetch_dicom_web` — prefetch a study into the DICOMweb disk cache via direct C-GET to `{storage_path}/dicomweb_cache/{study}/{series}/`. Queue: `settings.dicom_queue_name`. Requires `msg.study_uid`. Bypasses API memory tier. Idempotent (skips series with valid disk cache or `dcm_anon/` copy). A short retrieve publishes only the series that arrived whole, then raises naming the rest; a series the PACS refuses outright (nothing arrived, every instance failed — a SOP class this side cannot store) is skipped with a warning once a per-series run sees it (needs C-FIND counts), while one that arrives partially every time spends the retries and lands in the DLQ. Payload: `skip_if_anon` (default `True`).
- `anonymize_study_pipeline` — Record-aware DICOM anonymization (skip-guard + Patient anonymize + DICOM anonymize + submit to Record). Queue: `settings.dicom_queue_name`. Requires `msg.record_id`. Payload knobs: `save_to_disk`, `send_to_pacs`, `per_study_patient_id`. Downstream wraps via `run_anonymization(msg, ctx, extra_record_data=...)` to add project-specific Record fields.

Task name collision: `register_task()` in `chain.py` prevents project tasks from shadowing built-in tasks (identity check `existing is not task` → `PipelineConfigError`).
