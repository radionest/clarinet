## 1. Backend search criteria

- [x] 1.1 Add API fixtures/tests in `tests/integration/test_records_find_e2e_sort.py` for role, level, study, series, combined AND filters, patient isolation, and regular-user RBAC. Extend `test_body_filters_are_ignored` in `tests/integration/test_record_filter_options.py` with role/level. Verify with `timeout 300 uv run pytest tests/integration/test_records_find_e2e_sort.py tests/integration/test_record_filter_options.py -q -p no:cacheprovider > /tmp/test-patient-record-filters-backend.txt 2>&1`.
- [x] 1.2 Add `role_name` and `level` to `RecordSearchFilter` and `RecordSearchCriteria`, apply `RecordType.role_name` / `RecordType.level` equality in `_build_criteria_query`, and exclude both user-driven fields in `_FILTER_OPTIONS_EXCLUDES`. Reuse existing study/series predicates and the existing RecordType join.
- [x] 1.3 Re-run the backend command in 1.1; all tests must pass.

## 2. Frontend query and cache contract

- [x] 2.1 Add failing tests in `clarinet/frontend/test/utils/records_query_test.gleam`, `test/utils/record_filters_test.gleam`, and `test/cache/bucket_test.gleam` for role/level/study-series mapping, prefixed values, clear-preserves-sort, and distinct bucket topics.
- [x] 2.2 Extend `RecordsQuery`, `key_to_topic`, cache request serialization, `records_query.from_filters`, and the shared filter key lists/option helpers. Verify with `timeout 300 make frontend-test > /tmp/test-patient-record-filters-frontend.txt 2>&1`.

## 3. Patient filter controls

- [x] 3.1 Add patient-layout tests for Role, Level, and Study / Series selects and their patient-specific study/series options in `clarinet/frontend/test/detail_pages_layout_test.gleam`.
- [x] 3.2 Add page-specific filter definitions to `components/records_list.gleam`, pass empty definitions from Records/Admin, and supply the three definitions from `pages/patients/detail.gleam`. Load accessible record types and add En/Ru All Roles/All Levels/All Studies / Series labels.
- [x] 3.3 Run `timeout 300 make frontend-test > /tmp/test-patient-record-filters-frontend.txt 2>&1` and `timeout 120 make frontend-check > /tmp/check-patient-record-filters-frontend.txt 2>&1`.

## 4. Documentation and final gates

- [x] 4.1 Add the Unreleased/Added changelog entry and keep this change's proposal/design/spec aligned with the implementation.
- [x] 4.2 Run `timeout 600 make check > /tmp/check-patient-record-filters.txt 2>&1`, the backend command in 1.1, `timeout 300 make frontend-test > /tmp/test-patient-record-filters-frontend.txt 2>&1`, and `timeout 300 make frontend-build > /tmp/build-patient-record-filters-frontend.txt 2>&1`.
- [x] 4.3 Review the diff for unintended UI/API changes, no DB migration, and preserved RBAC/masking behavior. Mark completed tasks and report any unavailable live-browser smoke test explicitly.
