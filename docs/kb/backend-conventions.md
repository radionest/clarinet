---
applies_to:
  - "clarinet/**"
---

# Backend Development Guide

Deep reference: [Backend architecture](./architecture.md) (layers, lifespan, async-session rule), [Files and the anonymized-path contract](./files-and-anonymization.md).

## Async Programming

- Use `AsyncSession` for DB operations: `get_async_session` from `clarinet.utils.database`

The shared-session `asyncio.gather` rule: [AsyncSession is not concurrency-safe](./architecture.md#asyncsession-is-not-concurrency-safe).

## Lifespan Shutdown Pattern

Why shutdown must leave resources re-creatable: [Lifespan resources must be re-creatable](./architecture.md#lifespan-resources-must-be-re-creatable).

Pattern: shutdown the old resource, then immediately replace it with a fresh instance:
```python
# clarinet/files/_fs.py — reference implementation
def shutdown_fs_executor() -> None:
    global _fs_executor
    _fs_executor.shutdown(wait=False)
    _fs_executor = _make_executor()  # re-create for next lifespan
```

## Type Annotations & Imports

- Avoid circular imports; use relative imports within package
- Common type aliases in `clarinet/types.py` — read file directly for full list

### Type Parameters (PEP 695)

Use PEP 695 syntax for generics — Ruff UP040 flags old-style `TypeVar`:
```python
# Good — PEP 695
def func[T](x: T) -> T: ...


type Alias[T] = list[T]

# Bad — flagged by UP040
T = TypeVar("T")


def func(x: T) -> T: ...
```
Legacy `TypeVar` in `clarinet/repositories/base.py` and `clarinet/utils/common.py` is pre-existing and exempt until refactored.

## Error Handling

- Try blocks: max two function calls; no large try-except blocks
- Always log errors before handling

```python
from clarinet.exceptions.http import NOT_FOUND, CONFLICT
from clarinet.utils.logger import logger

try:
    item = await session.get(Model, item_id)
    await session.commit()
except IntegrityError as e:
    await session.rollback()
    logger.error(f"Database integrity error: {e}")
    raise CONFLICT.with_context("Item already exists")
```

## Configuration

- Env vars: `CLARINET_` prefix; TOML files: `settings.toml`, `settings.custom.toml`
- See `clarinet/settings.py` for all available settings (admin, session, recordflow, etc.)

### RecordType Config System

Config modes (TOML / Python) — see `docs/kb/config-package.md` for details.

Config loader: `clarinet/utils/config_loader.py` (TOML/JSON discovery).
- TOML takes precedence when both formats exist for the same stem
- Sidecar schema: `{name}.schema.json` loaded automatically when `data_schema` absent
- `file_registry.toml`/`.json` and `*.schema.json` excluded from config discovery

Bootstrap uses `reconcile_config()` from `clarinet/utils/bootstrap.py` — dispatches by mode.

## Database & API

- SQLModel for models; AsyncSession for operations — see `docs/kb/models.md`
- Repository pattern in `clarinet/repositories/` — see `docs/kb/repositories.md`
- API DI aliases and router patterns — see `docs/kb/api-layer.md`
- Never query DB directly in routers; use repository/service layer

## File path resolution

Entry-point contract, strict vs lenient modes and where each is chosen:
[`Files` is the entry point for path resolution](./files-and-anonymization.md#files-is-the-entry-point-for-path-resolution),
[Safe by default: no silent raw-UID fallback](./files-and-anonymization.md#safe-by-default-no-silent-raw-uid-fallback).

```python
from clarinet.files import Files

# Strict (raises AnonPathError for not-yet-anonymized records)
f = Files(record)
f.dir()  # working directory at record's level
f.resolve("mask")  # absolute path for a FileDefinition name

# Lenient — falls back to raw UIDs; use in UX layer / Slicer context
f = Files(record, fallback=True)

# Same lenient behavior in one call
f = Files.for_reader(record)

# Stateless all-levels renderer (AnonymizationService, CLI, tests)
dirs = Files.working_dirs(patient=..., study=..., series=...)

# Pattern-only render, no working-dir computation
rendered = Files.render_for(record, pattern)

# Checksums for registered files
sums = await Files(record).checksums()
single = await Files.checksum(path)
```

`clarinet.files`'s public surface is six names, not just `Files` and
`AnonPathError`: also `PLACEHOLDER_REGEX` and three path-safety primitives —
`validate_file_pattern`, `assert_path_safe_value`, `join_within` — meant to
be imported the same way (`from clarinet.files import join_within`). See
[Files and the anonymized-path contract — Path-safety guards](./files-and-anonymization.md#path-safety-guards)
for what each one guards. Everything else under `clarinet/files/_*` is a
private implementation leaf; never import those directly.

## Service Layer Overview

Each service has its own guide under `docs/kb/` — `recordflow-service.md`, `pipeline-service.md`, `dicomweb-proxy.md`, `dicom-client.md`, `slicer-service.md`, and the image-processing section of `imaging-stack.md`.

- `services/recordflow/` — Record workflow DSL engine
- `services/pipeline/` — Distributed task queue (TaskIQ + RabbitMQ)
- `services/dicomweb/` — DICOMweb proxy for OHIF
- `services/dicom/` — DICOM client (pynetdicom)
- `services/slicer/` — 3D Slicer integration
- `services/image/` — Image processing (numpy)
- `services/record_service.py` — Record mutations with RecordFlow triggers + `check_files()` (auto-unblock, checksum comparison, file-change notifications)
- `services/study_service.py` — Study management with entity-creation triggers

`clarinet/client.py` — `ClarinetClient`: HTTP client to own API (used by RecordFlow and pipeline tasks). See file for full method list.

## Admin Management

CLI: `uv run clarinet admin create`, `uv run clarinet admin reset-password`. Auto-created on `clarinet db init`.

## Alembic Migrations

Who owns the `alembic/` history and what a schema change ships instead:
[Who owns migrations](./persistence.md#who-owns-migrations).
`make db-upgrade` / `db-downgrade` / `db-migration` wrap `uv run alembic` for a
developer-local, gitignored `alembic/` + `alembic.ini` scratch setup only.
