# Backend Development Guide

Deep reference: [Backend architecture](../docs/kb/architecture.md) (layers, lifespan, async-session rule), [Files and the anonymized-path contract](../docs/kb/files-and-anonymization.md).

## Async Programming

- Use `AsyncSession` for DB operations: `get_async_session` from `clarinet.utils.database`

### `asyncio.gather` + AsyncSession

`AsyncSession` is **not concurrency-safe**. All repositories in a single request share one session (and one DB connection) via FastAPI DI.

**Do NOT use `asyncio.gather()` with multiple queries on a shared session.** Concurrent use is unsupported even for read-only queries: `asyncpg` connections handle one query at a time, so concurrent coroutines block each other or fail with `InterfaceError` ("another operation is in progress"). This appears to work on SQLite only because `aiosqlite` serializes operations through a dedicated thread.

Use sequential `await` for all queries on a shared session. If true parallelism is needed, each coroutine must create its own session (via session factory) to get a separate connection from the pool.

## Lifespan Shutdown Pattern

Resources initialized in `lifespan()` and shut down in its `finally` block must be **re-creatable** for test compatibility. Multiple tests may invoke `lifespan()` sequentially in the same process. If `shutdown()` destroys a module-level singleton without recreating it, subsequent lifespans fail.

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

## Logging

- Levels: DEBUG (detail), INFO (events), WARNING (unexpected), ERROR (failures), CRITICAL (system)

```python
from clarinet.utils.logger import logger

logger.info(f"User {user_id} created new record")
logger.error(f"Failed to connect to database: {error}")
```

Log file format and jq recipes: `.claude/rules/test-debugging.md` (read when editing tests/).

## Configuration

- Env vars: `CLARINET_` prefix; TOML files: `settings.toml`, `settings.custom.toml`
- See `clarinet/settings.py` for all available settings (admin, session, recordflow, etc.)

### RecordType Config System

Config modes (TOML / Python) — see `clarinet/config/CLAUDE.md` for details.

Config loader: `clarinet/utils/config_loader.py` (TOML/JSON discovery).
- TOML takes precedence when both formats exist for the same stem
- Sidecar schema: `{name}.schema.json` loaded automatically when `data_schema` absent
- `file_registry.toml`/`.json` and `*.schema.json` excluded from config discovery

Bootstrap uses `reconcile_config()` from `clarinet/utils/bootstrap.py` — dispatches by mode.

## Database & API

- SQLModel for models; AsyncSession for operations — see `models/CLAUDE.md`
- Repository pattern in `clarinet/repositories/` — see `repositories/CLAUDE.md`
- API DI aliases and router patterns — see `api/CLAUDE.md`
- Never query DB directly in routers; use repository/service layer

## File path resolution

`Files` (`clarinet/files/facade.py`, `from clarinet.files import Files`) is the
sole public entry point for on-disk path resolution. Models carry no path logic.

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

Nothing in `clarinet/api/` catches `AnonPathError` — leniency is a call-site
decision made in the service layer (`fallback=True` / `Files.for_reader`)
before a router ever sees a path.

`clarinet.files`'s public surface is six names, not just `Files` and
`AnonPathError`: also `PLACEHOLDER_REGEX` and three path-safety primitives —
`validate_file_pattern`, `assert_path_safe_value`, `join_within` — meant to
be imported the same way (`from clarinet.files import join_within`). See
[Files and the anonymized-path contract — Path-safety guards](../docs/kb/files-and-anonymization.md#path-safety-guards)
for what each one guards. Everything else under `clarinet/files/_*` is a
private implementation leaf; never import those directly.

## Service Layer Overview

Each service has its own CLAUDE.md — see `services/*/CLAUDE.md` for details.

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

## Session Management

Session-based auth (fastapi-users, `AccessToken`). Subcommands of `uv run clarinet session`:
`stats`, `cleanup [--days N]`, `cleanup-once`, `list-user UID`, `revoke-user UID`,
`cleanup-all` (asks for confirmation). Helpers live in `clarinet/utils/session.py`;
the long-running cleanup loop is `SessionCleanupService` in `clarinet/services/session_cleanup.py`.

The session cookie is scoped to `Path=root_url` (`ScopedCookieTransport` in
`api/auth_config.py`) so apps under different sub-paths of one host keep separate
sessions. Login and logout also expire a legacy `Path=/` cookie: Starlette keeps the
last duplicate cookie and browsers send the broadest path last, so a leftover one
would shadow the scoped cookie. A root deploy (`root_url=""`) co-hosted with
sub-path apps still sets `Path=/` and collides — it needs its own `cookie_name`.

### Auth caching

`DatabaseStrategy.read_token` and the `X-Internal-Token` path check the DB on
every request; there is no user cache to evict. The one cache is
`current_dicomweb_user` (`api/dependencies.py`) on `/dicom-web`: a session cookie
that passed the role check is reused for `session_cache_ttl_seconds` (`0`
disables), keyed by `(token, client IP)` so a hit cannot bypass
`session_ip_check`, and never evicted — a revoked, deactivated, de-roled, expired
or idle-timed-out session keeps image access for up to that long. Never add eviction calls to it;
that is the design. `read_token` writes `last_accessed` at most every
`min(60 s, max(idle_timeout − session_cache_ttl_seconds, 0) / 2)` (60 s with the
idle timeout off), as a Core `UPDATE` — the TTL comes out of the idle budget
because a `/dicom-web` cache hit skips `read_token` (#680). A TTL at or above
the idle timeout still times out an image-only session.

### Failed-auth throttling

`api/auth_config.py` counts failed logins per account **as seen from one client
IP** (lowercased email + IP — an email-only lock would let any peer who knows an
address keep its owner out of the web UI, and only an API restart clears the
in-process counters) and per
client IP in a fixed window that opens at the first failure and lasts
`login_lockout_minutes` (`0` disables); past `login_max_failures_per_account` /
`login_max_failures_per_ip` the login endpoint answers **429** until it closes.
Attempts are counted before the password check and taken back on success, so
a parallel burst cannot outrun the limit.
A wrong `X-Internal-Token` spends the same per-IP budget, and a locked IP has
the header ignored — the token is derived from `admin_password`, so it would
otherwise be an unthrottled password oracle. Loopback is exempt on the token
path only (in-process RecordFlow + co-located workers). Counters are in-memory:
per-process, cleared by an API restart. Per-IP limiting trusts
`request.client.host`, i.e. uvicorn's proxy-header handling — behind a proxy
on another host set `FORWARDED_ALLOW_IPS` **to that proxy's IP**, or every user
shares the proxy's IP. Never `*`: uvicorn then takes the leftmost
`X-Forwarded-For` entry, which the client controls — a fresh value per request
voids the per-IP budget, and `127.0.0.1` claims the loopback exemption.
Tests: the autouse `_reset_auth_throttle` fixture clears the counters.

## Alembic Migrations

The framework ships no migrations: each downstream project owns its `alembic/`
history (`clarinet init-migrations`, `clarinet db migrate create`), and a schema
change here ships a CHANGELOG **Downstream migration** note instead — see
[Who owns migrations](../docs/kb/persistence.md#who-owns-migrations).
`make db-upgrade` / `db-downgrade` / `db-migration` wrap `uv run alembic` for a
developer-local, gitignored `alembic/` + `alembic.ini` scratch setup only.
