## Why

Every open `GET /api/events` Server-Sent Events stream keeps a pooled database
connection checked out until the client disconnects (#673). The per-request
session dependency `get_async_session` (`clarinet/utils/database.py`, wrapping
`db_manager.get_async_session` at `clarinet/utils/db_manager.py:195-212`, which
eagerly runs `await session.connection()`) has request scope: FastAPI tears
down `yield` dependencies only after the response ends — the default
`scope="request"` — and for a `StreamingResponse` that is the client
disconnect. The cause is the session's lifetime, not the SSE handler.

Giving the session function scope changes three observable behaviours, and this
change accepts all three:

- **Commit failure at the end of a request**: the client used to receive
  `200 {"ok": true}` while the `IntegrityError` was raised afterwards, after
  the response; now the client receives an error response (500).
- **`BackgroundTasks` ordering**: handler → background task → dependency exit
  becomes handler → dependency exit → background task.
- **Streaming responses**: a `StreamingResponse` no longer keeps a pooled
  connection during transmission — this is the #673 fix itself.

## What Changes

**The declaration**
- From: nine `Depends(get_async_session)` declaration sites —
  `clarinet/api/dependencies.py` (1, the `SessionDep` alias),
  `clarinet/api/auth_config.py` (4: `get_user_db`, `get_database_strategy`,
  `current_active_user`, `optional_current_user`) and
  `clarinet/api/routers/auth.py` (4: `validate_session`, `refresh_session`,
  `get_active_sessions`, `revoke_session`).
- To: one `SessionDep` alias in `clarinet/utils/database.py`, declared as
  `Annotated[AsyncSession, Depends(get_async_session, scope="function")]`;
  every framework dependency and route consumes that single alias
  (`clarinet/api/dependencies.py` imports and re-exports it and removes its
  local alias).

**The lifetime**
- From: the session is committed and closed after the response ends and after
  background tasks run — for a `StreamingResponse`, at the client disconnect.
- To: the session is committed and closed with the path operation function —
  after the handler returns and before the response is sent.

**The client-visible commit failure**
- From: a commit failure at the end of the request was raised after the client
  had already received `200 {"ok": true}`.
- To: the client receives an error response (500).

**Background-task ordering**
- From: handler → background task → session teardown.
- To: handler → session teardown → background task. A background task may use
  only state loaded before the handler returned; anything more opens its own
  session with `db_manager.get_async_session_context()`. Today's one hidden
  consumer — `clarinet/api/routers/record.py` handing an ORM result to
  `BackgroundTasks` — succeeds with the session closed: the exporters read the
  `file_registry` property, built from the eagerly loaded `file_links` M2M.

**Docs**
- `CHANGELOG.md`: the Fixed entry (#673) and the Changed entry with the
  downstream note.
- `docs/kb/architecture.md`: "Request session lifetime".
- `docs/kb/api-deps.md`: the `SessionDep` row.

Non-Goals:

- Issue #682 is NOT fixed here and stays open: `/dicom-web` holds its
  connection during the handler — a different problem.
- No lazy checkout in `get_async_session`.
- No change to `events_stream`, `clarinet/utils/db_manager.py`, `read_token`,
  the SSE generator, settings, frontend or OpenAPI; `clarinet/api/routers/sse.py`
  is not edited and no handler calls `await session.close()`.

## Capabilities

### New Capabilities

- `request-session-lifetime`: when the per-request `AsyncSession` ends
  relative to the response and background tasks — an open event stream holds no
  pooled connection, a commit failure at the end of a request is reported to
  the client, and background tasks run after the session is closed.

### Modified Capabilities

None.

## Impact

- Backend: `clarinet/utils/database.py` (the `SessionDep` alias),
  `clarinet/api/dependencies.py` (re-export; local alias removed),
  `clarinet/api/auth_config.py`, `clarinet/api/routers/auth.py`.
  `clarinet/api/routers/sse.py` is not edited.
- Tests: new `tests/utils/asgi_probe.py`, new tests in
  `tests/integration/test_sse_endpoint.py` and the new
  `tests/test_session_scope.py` — all written before the implementation: the
  five contract tests fail before it, and the regression controls pass before
  and after (tasks.md).
- Docs: `CHANGELOG.md`, `docs/kb/architecture.md`, `docs/kb/api-deps.md`.
- No DB migration, no settings change, no frontend change, no OpenAPI change.
