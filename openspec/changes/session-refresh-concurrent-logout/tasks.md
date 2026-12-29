## 1. Tests first

- [x] 1.1 `tests/test_auth_cache.py`: `TestSessionRefreshWrites` —
  `test_extends_expiry` and `test_session_deleted_mid_request_returns_401`
  (the #665 wrapper pattern: a patched `AsyncSession.execute` deletes the row
  after the endpoint's `SELECT`). Verify: on the unchanged router
  `test_session_deleted_mid_request_returns_401` fails with
  `StaleDataError ... expected to update 1 row(s); 0 were matched` while
  `test_extends_expiry` passes.

## 2. Implementation

- [x] 2.1 `clarinet/api/routers/auth.py`: `refresh_session` writes
  `expires_at` / `last_accessed` with a Core `UPDATE` keyed on the token and
  answers 401 when 0 rows match. Verify:
  `tests/test_auth_cache.py::TestSessionRefreshWrites` → 2 passed.
- [x] 2.2 `clarinet/utils/session.py`: remove `extend_session`;
  `tests/test_utils.py`: remove `test_extend_session` and
  `test_extend_session_not_found`. Verify: `grep -rn extend_session clarinet tests`
  prints nothing; `tests/test_auth_cache.py tests/test_utils.py` → 42 passed.

## 3. Docs and changelog

- [x] 3.1 `docs/kb/api-urls.md`: the `/api/auth/session/refresh` row documents
  the 401; `CHANGELOG.md` Unreleased `### Fixed` gains the #672 bullet and
  `### Breaking` the `extend_session` removal.

## 4. Final gates

- [x] 4.1 `make check` passes;
  `openspec validate session-refresh-concurrent-logout --strict --no-interactive`
  exits 0 from the repository root.
