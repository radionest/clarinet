## Context

The per-request session is produced by `get_async_session`
(`clarinet/utils/database.py`), a `yield` dependency wrapping
`db_manager.get_async_session` (`clarinet/utils/db_manager.py:195-212`), which
eagerly runs `await session.connection()` — the pooled connection is checked
out as soon as the dependency resolves. FastAPI tears down `yield` dependencies
only after the response ends (the default `scope="request"`), and for a
`StreamingResponse` that is the client disconnect. The cause is the session's
lifetime, not the SSE handler.

Nine real declarations of the dependency exist today, in three files:

| File | Declarations |
|---|---|
| `clarinet/api/dependencies.py` | 1 — the `SessionDep` alias, consumed by the repository and auth dependencies |
| `clarinet/api/auth_config.py` | 4 — `get_user_db`, `get_database_strategy`, `current_active_user`, `optional_current_user` |
| `clarinet/api/routers/auth.py` | 4 — `validate_session`, `refresh_session`, `get_active_sessions`, `revoke_session` |

One hidden consumer pins the background-task contract:
`clarinet/api/routers/record.py` hands an ORM result to `BackgroundTasks` —
the exporters read the `file_registry` property, built from the eagerly loaded
`file_links` M2M. It succeeds with the session closed.

## Goals / Non-Goals

**Goals:**

- One declaration of the per-request session, with `scope="function"`; every
  framework-provided dependency and route consumes it through that single
  alias.
- An open SSE stream holds no pooled connection.
- A commit failure at the end of a request is reported to the client as an
  error response, instead of a success response followed by a post-response
  exception.
- Background tasks run after the session is closed and rely only on state
  loaded before the handler returned.

**Non-Goals:**

- Issue #682 is not fixed here and stays open: `/dicom-web` holds its
  connection during the handler — a different problem.
- No lazy checkout in `get_async_session`.
- No change to `events_stream`, `clarinet/api/routers/sse.py` (not edited), the
  SSE generator, `clarinet/utils/db_manager.py`, `read_token`, settings,
  frontend or OpenAPI; no `await session.close()` anywhere in handlers.

## Decisions

### `SessionDep` is the single declaration with `scope="function"`

`clarinet/utils/database.py` declares
`SessionDep = Annotated[AsyncSession, Depends(get_async_session, scope="function")]`.
`clarinet/api/dependencies.py` imports and re-exports `SessionDep` and removes
its local alias; `clarinet/api/auth_config.py` and `clarinet/api/routers/auth.py`
replace their four raw declarations each with `session: SessionDep` (in
`clarinet/api/routers/auth.py` the parameter moves ahead of defaulted
parameters). With the alias as the only declaration, no route can bind a
request-scoped session.

### The SSE handler stays untouched

`clarinet/api/routers/sse.py` is not edited and no handler calls
`await session.close()`: the fix is the session's lifetime. The session now
ends when the path operation function returns — before the response is sent —
so a `StreamingResponse` transmits without a pooled connection checked out.

### Background tasks may use only pre-loaded state

With `scope="function"` the teardown order becomes handler → session exit →
background task. The one hidden consumer today (`clarinet/api/routers/record.py`
handing an ORM result to `BackgroundTasks`) succeeds with the session closed,
because the exporters read the `file_registry` property built from the eagerly
loaded `file_links` M2M. A background task that needs further state opens its
own session with `db_manager.get_async_session_context()`.

### The three observable behaviour changes are accepted

- A commit failure at the end of the request surfaces as an error response
  (500) to the client, instead of `200 {"ok": true}` followed by an
  `IntegrityError` raised after the response.
- `BackgroundTasks` run after the session is closed: handler → exit →
  background, previously handler → background → exit.
- A `StreamingResponse` no longer keeps a pooled connection during
  transmission — the #673 fix itself.

### `get_user_db` is a coroutine factory, not a `yield` dependency

`get_user_db` becomes a plain coroutine returning
`SQLModelUserDatabaseAsync(session, User)` (`return`, not `yield`) and still takes
`session: SessionDep`. FastAPI gives a `yield` dependency without an explicit scope
a computed scope of `"request"` and raises `DependencyScopeError` when such a
dependency depends on `SessionDep` (`scope="function"`). Giving `get_user_db` an
explicit function scope at its call sites does not work either: fastapi-users'
internal `Depends(...)` declarations for the user manager pass no `scope=`, so
`get_user_manager` would remain a request-scoped generator depending on a
function-scoped dependency and fail the same check. A plain coroutine factory has
no teardown stack entry at all and never extends the session's lifetime.

`get_user_manager` stays a `yield` generator with `Depends(get_user_db)`
(`scope=None`): it passes the scope check, and its post-yield body does nothing with
the session, so its later request-scoped teardown never touches the session. The
only direct caller of `get_user_db`, `validate_session`
(`clarinet/api/routers/auth.py`), now uses `user_db = await get_user_db(session)`
instead of `async for ... in get_user_db(session)`.

Downstream consequence: code that calls `get_user_db` directly via `async for` must
switch to `await get_user_db(session)`, and a `yield` override of `get_user_db`
that depends on `SessionDep` must also become a plain coroutine.
