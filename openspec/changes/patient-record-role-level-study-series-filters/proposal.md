## Why

The patient detail Records table can only filter by status. Users working through a patient's records also need to narrow by the record type's RBAC role, DICOM level, and displayed study/series context. These filters must run in `POST /records/find`: the patient page fetches one 100-row bucket, so filtering only loaded rows would silently miss matches.

## What Changes

- Add optional `role_name` and `level` criteria to the existing record-search contract. `study_uid` and `series_uid` already exist and remain exact-match filters.
- Add Role, Level, and Study / Series dropdowns beside the patient page's status filter. Role options come from accessible record types; level options are PATIENT/STUDY/SERIES; study/series options come from the current patient's studies and nested series.
- Represent the combined selector as `study:<uid>` or `series:<uid>` in the frontend filter dict, then translate it to the corresponding backend UID criterion. All selected filters compose with AND and use a fresh server-side bucket/cursor.
- Extend cache identity, request serialization, clear-filter handling, and En/Ru labels. Other record-list pages do not display the new controls, and patient filters remain in-memory.

## Capabilities

### New Capabilities

- `records-list`: patient-scoped role, level, and study/series filtering through the existing server-side record bucket contract.

### Modified Capabilities

None — `openspec/specs/` has no records-list capability today.

## Impact

- Backend: `clarinet/models/record.py`, `clarinet/repositories/record_repository.py`, and the filter-options exclusion set in `clarinet/api/routers/record.py`.
- Frontend: the shared records-list config, patient detail page, record filter/query helpers, bucket key/request serialization, and i18n catalogue.
- Tests: `tests/integration/test_records_find_e2e_sort.py`, `tests/integration/test_record_filter_options.py`, and the existing Gleam query/filter/bucket/detail-layout test modules.
- Docs: `CHANGELOG.md` and this OpenSpec change.
- No DB migration, dependency, endpoint, or masking/RBAC policy change.
