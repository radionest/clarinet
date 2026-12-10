## Context

`RecordSearchFilter` already accepts `study_uid` and `series_uid`, and `RecordRepository._build_criteria_query` already joins `RecordType` and applies those UID predicates. Adding user-selected `role_name: str | None` and `level: DicomQueryLevel | None` to the filter/criteria pair is sufficient for role and level; the router's `model_dump` criteria builder passes them through automatically. User-selected `role_name` remains distinct from the RBAC `role_names` set.

The patient page owns an in-memory filter dict. `records_query.from_filters` turns it into `cache.bucket.RecordsQuery`, which is both the cache key and the `/records/find` request source. Every filter change already emits `FetchBucket`, starting with cursor `None`.

## Goals / Non-Goals

**Goals:**

- Exact, composable server-side filtering by role, level, study, and series within the patient/RBAC scope.
- One Study / Series selector whose study option includes both study- and series-level records in that study, while a series option matches only that series.
- Patient-specific study/series options and no new controls on other record-list pages.
- Clear filters resets status/role/level/study-series while preserving sort.

**Non-Goals:**

- No free-text description search, multi-select, Load More UI, or patient-route URL/localStorage persistence.
- No filtering by a null/unset record-type role; the Role dropdown lists named roles only.
- No changes to RBAC, response masking, cursor format, or other pages' visible filter bars.

## Decisions

### Exact AND semantics

Every supplied criterion narrows the query. A study selection maps only to `study_uid`; a series selection maps only to `series_uid`. Mismatched combinations return an empty page rather than being reinterpreted as OR.

### Prefixed combined-selector values

The UI filter dict stores `study_series=study:<uid>` or `series:<uid>`. DICOM UIDs cannot contain `:`, so the prefix is unambiguous. `records_query.from_filters` converts the value into exactly one of `study_uid`/`series_uid`; unknown or malformed values produce no UID criterion.

### Option sources

Role values are sorted and deduplicated from the caller's accessible record-type cache. Levels are static PATIENT/STUDY/SERIES values. Study and series labels are built from `patient.studies`, keeping the selector patient-scoped instead of deriving incomplete options from the first 100 records.

### Page-specific shared-widget filters

`records_list.Config` carries a list of additional filter definitions rendered by the existing `filter_select`. Records/Admin configurations pass an empty list; patient detail supplies the three new definitions. This avoids three near-identical global feature flags.

## Risks / Trade-offs

- A role option may have no records for the current patient because role metadata is global rather than patient-distinct. This is acceptable: selecting it correctly returns an empty patient-scoped page, while role coverage is complete rather than limited to loaded rows.
- Role/level predicates must compose with the existing RBAC predicate, not replace it. Integration tests cover a named role outside a regular user's roles.
- New `RecordsQuery` dimensions must participate in cache topics and request bodies together. Bucket tests pin this identity contract.

## Migration Plan

No migration or compatibility break. Older clients omit the optional fields; older servers reject the new fields but are not targeted by the new frontend bundle. Rollback is a normal code revert.

## Open Questions

None.
