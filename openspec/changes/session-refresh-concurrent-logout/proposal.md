## Why

`POST /api/auth/session/refresh` extended the session by mutating the loaded
`AccessToken` instance and committing, so a logout, revoke or session-limit
eviction that deleted the row between the endpoint's `SELECT` and its commit
surfaced as `StaleDataError` and the caller received a 500 for a session that
no longer exists — the same race #665 fixed in `DatabaseStrategy.read_token`
(Issue #672).

## What Changes

- The endpoint's expiry write becomes a criteria-based Core `UPDATE` keyed on
  the session token, mirroring the landed #665 fix: a row deleted meanwhile
  matches 0 rows and the endpoint answers 401 like an unknown session.
- `clarinet.utils.session.extend_session` carried the same ORM-mutating write
  with no production callers; it is removed together with its two tests so one
  refresh path remains.
- Spec: a new `session-refresh` capability captures the endpoint's contract.
- CHANGELOG entries under Unreleased `### Fixed` (the 401) and `### Breaking`
  (the helper removal); the `docs/kb/api-urls.md` row documents the 401.

## Capabilities

### New Capabilities

- `session-refresh`: the endpoint extends a live session and answers 401 for a
  session deleted mid-request.

### Modified Capabilities

None.

## Impact

- Code: `clarinet/api/routers/auth.py`, `clarinet/utils/session.py`; tests:
  `tests/test_auth_cache.py`, `tests/test_utils.py`.
- Docs: `docs/kb/api-urls.md`, `CHANGELOG.md`.
- OpenSpec: this change folder `openspec/changes/session-refresh-concurrent-logout/`
  (incl. `.openspec.yaml`).
- No DB schema, dependency or lockfile change; no other endpoint's contract
  changes.

## Non-Goals

- No change to `read_token`'s sliding refresh, the session limit or the idle
  timeout.
- No shared refresh helper is re-introduced — the endpoint stays the one
  refresh path.
- No opt-out or new request parameters on the endpoint.
