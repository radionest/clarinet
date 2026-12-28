## ADDED Requirements

### Requirement: Server-side role and level filters

`POST /records/find` SHALL accept optional `role_name` and `level` fields. It SHALL match `role_name` exactly against `RecordType.role_name` and `level` exactly against `RecordType.level` (`PATIENT`, `STUDY`, or `SERIES`). These predicates MUST compose with all other supplied filters and with the caller's RBAC scope using AND.

#### Scenario: Role and level match

- **WHEN** a patient has records of several record types and the client posts a role and level shared by only some of those types
- **THEN** every returned record has the requested role and level
- **AND** records outside the patient scope are excluded

#### Scenario: Mismatched combination

- **WHEN** the client supplies a role and level that no single record type has together
- **THEN** the response contains no items

#### Scenario: User-selected role does not widen RBAC

- **WHEN** a non-superuser posts `role_name` for a role they do not hold
- **THEN** no records of that role are returned
- **AND** the response does not bypass the existing `role_names` access predicate

### Requirement: Combined Study / Series selector

The patient Records filter bar SHALL provide one Study / Series selector populated from the current patient's studies and nested series. Its internal values SHALL distinguish `study:<uid>` from `series:<uid>` and SHALL translate them to `study_uid` and `series_uid`, respectively, in the server query.

#### Scenario: Study option

- **WHEN** the user selects a study
- **THEN** the query filters by that `study_uid`
- **AND** both study-level records and series-level records belonging to the study are eligible

#### Scenario: Series option

- **WHEN** the user selects a series
- **THEN** only records whose `series_uid` exactly matches that series are eligible

#### Scenario: Selector remains patient-scoped

- **WHEN** the selected UID also occurs in a request with a different `patient_id`
- **THEN** the patient detail page's forced patient criterion still excludes records of every other patient

### Requirement: Patient Role and Level controls

The patient Records filter bar SHALL render Role and Level dropdowns in addition to its existing Status dropdown. Role options SHALL be sorted and deduplicated from accessible record types; Level options SHALL include PATIENT, STUDY, and SERIES. Other record-list pages MUST NOT gain these visible controls.

#### Scenario: Controls render with patient options

- **WHEN** a patient with studies and series is displayed
- **THEN** the Records card contains Role, Level, and Study / Series selects
- **AND** the Study / Series options include labels derived from that patient's study date/description and series modality/description

#### Scenario: Filter change starts a fresh query

- **WHEN** the user changes any new filter
- **THEN** the page emits a fetch for the bucket representing all active filters
- **AND** pagination starts with no cursor rather than filtering only loaded rows

### Requirement: Cache identity and request serialization

Every role, level, study UID, and series UID criterion SHALL be represented in the frontend `RecordsQuery`, serialized into `/records/find`, and included in the bucket topic. Queries differing in any of these dimensions MUST NOT share a cache bucket.

#### Scenario: Different roles use different buckets

- **WHEN** two otherwise identical queries select different roles
- **THEN** their bucket topics differ

#### Scenario: Study and series selections use different buckets

- **WHEN** one query selects a study and another selects a series
- **THEN** their bucket topics differ and their request bodies contain the corresponding UID field

### Requirement: Clear filters preserves sorting

The shared clear-filter operation SHALL remove `status`, `role`, `level`, and `study_series` along with the existing user-controlled filters, while preserving `sort` and `sort_dir`. Patient-detail filters SHALL remain in-memory only.

#### Scenario: Clear combined filters

- **WHEN** status, role, level, and study/series filters are active together with a non-default sort
- **THEN** Clear filters removes all filtering dimensions
- **AND** the sort selection remains active
