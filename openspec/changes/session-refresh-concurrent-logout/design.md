## Context

`refresh_session` (`clarinet/api/routers/auth.py`) selected the caller's
`AccessToken` row, mutated the loaded instance and committed. A logout, revoke
or session-limit eviction deleting the row inside that window made the ORM
flush fail with `StaleDataError` and the caller got a 500.
`DatabaseStrategy.read_token` hit the same race and already fixed it (#665):
its activity write is a criteria-based Core `UPDATE`, which matches 0 rows
against a deleted row instead of raising.

## Goals / Non-Goals

- Goals: the refresh write survives a concurrent deletion and answers 401; one
  refresh path in the framework.
- Non-Goals: no change to `read_token`'s sliding refresh, the session limit or
  the idle timeout; no shared refresh helper.

## Decisions

- Fix the endpoint the way #665 fixed `read_token`: the expiry write becomes a
  Core `UPDATE` keyed on the token and 0 matched rows answer 401 like an
  unknown session. The initial `SELECT` stays — `created_at` feeds the
  absolute-timeout cap and the not-found 401.
- `clarinet.utils.session.extend_session` duplicated the ORM-mutating write
  with no production callers; it is deleted with its tests instead of fixed.
- The race is pinned with the #665 test wrapper: a patched
  `AsyncSession.execute` deletes the row right after the endpoint's `SELECT`.
- New capability `session-refresh` — no existing spec covers the endpoint; the
  helper removal is a CHANGELOG Breaking entry, not spec content.

## Risks / Mitigations

- Downstream code importing `extend_session` breaks at import time: the
  CHANGELOG Breaking entry names the replacement (compute the expiry and issue
  the criteria-based `update(AccessToken)` themselves).
- `rowcount` semantics across engines: SQLite and PostgreSQL both report the
  matched-row count for a criteria-based `UPDATE`, so the 401 path behaves the
  same on both.

## Migration

None in the framework beyond the removed helper. Downstream callers of
`extend_session` compute the new expiry and write it with a criteria-based
`update(AccessToken).where(col(AccessToken.token) == token)`, or call
`POST /api/auth/session/refresh`.
