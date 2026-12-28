## 1. Tests first

- [ ] 1.1 `tests/utils/asgi_probe.py`: `use_pool` (dedicated file-backed SQLite engine with a real
  pool and foreign keys on) and `Stream` (one in-flight request driven at ASGI level)
- [ ] 1.2 `tests/integration/test_sse_endpoint.py`:
  `test_open_stream_holds_no_pooled_connection`,
  `test_open_stream_does_not_starve_the_next_one` — both fail before the change
- [ ] 1.3 `tests/test_session_scope.py`:
  `test_session_dependency_is_declared_once_with_function_scope`,
  `test_no_second_declaration_of_the_session_dependency`,
  `test_commit_failure_at_the_end_of_a_request_is_an_error_response` — fail before the change;
  regression control `test_record_type_background_export_needs_only_loaded_state`

## 2. Implementation

- [ ] 2.1 `clarinet/utils/database.py`: `SessionDep = Annotated[AsyncSession, Depends(get_async_session, scope="function")]`
- [ ] 2.2 `clarinet/api/dependencies.py`: import and re-export `SessionDep`; remove the local alias
- [ ] 2.3 `clarinet/api/auth_config.py`: `get_user_db`, `get_database_strategy`,
  `current_active_user`, `optional_current_user` take `session: SessionDep`
- [ ] 2.4 `clarinet/api/routers/auth.py`: `validate_session`, `refresh_session`,
  `get_active_sessions`, `revoke_session` take `session: SessionDep`, moved ahead of defaulted
  parameters
- [ ] 2.5 Verify: both test files green and the DB-only suite green

## 3. Regression controls

- [ ] 3.1 `tests/integration/test_sse_endpoint.py`: `test_stream_pings_while_idle`,
  `test_stream_ends_with_auth_expired_after_logout`

## 4. Documentation

- [ ] 4.1 `CHANGELOG.md`: the Fixed entry (#673) and the Changed entry with the downstream note
- [ ] 4.2 `docs/kb/architecture.md`: "Request session lifetime"
- [ ] 4.3 `.claude/rules/api-deps.md`: the `SessionDep` row
