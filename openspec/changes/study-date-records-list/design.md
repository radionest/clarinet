## Context

No new data is needed: `Study.date: date` is a required DB column
(`clarinet/models/study.py:23`), `StudyRead` inherits it, so `POST
/records/find` and `GET /records/{id}` already return `study.date`, and the
frontend already decodes it (`clarinet/frontend/src/api/records.gleam:194` →
`models.Study.date: String`, `clarinet/frontend/src/api/models.gleam:25`).

The cell is rendered by `format_study_series_summary`
(`clarinet/frontend/src/components/records_list.gleam:399-427`), which uses
only `study.study_description`. The widget is shared by the Records page and
the patient detail page (`show_study_series: True` in
`pages/records/list.gleam:243` and `pages/patients/detail.gleam:548`); the
Admin page has it off (`pages/admin.gleam:719`). One change fixes both pages.

Masking: for anonymized patients viewed by non-superusers (record types with
`mask_patient_data=True`), the API already replaces `study.date` with
sentinel `1976-01-01` (`clarinet/api/masking.py:43`, `:154`) and the UI
displays it verbatim — same as the Studies section via
`entity_link.gleam:49`.

Sort machinery today: `SortOrder` Literal (`clarinet/utils/pagination.py:12-26`),
`_SORT_SPECS` + `_SortColumnKind` in
`clarinet/repositories/record_repository.py` (`MODALITY_ALIAS` kind does a
per-query `aliased(Series)` outerjoin in `find_page`), generic keyset paths
`_keyset_where` (nullable branch `:295-305`) and `encode_cursor` via
`_SORT_SPECS[sort].extract_key`. Frontend mirror: `SortOrder` ADT +
`sort_to_backend_string` in `cache/bucket.gleam`, `parse_sort` in
`utils/records_query.gleam`, `table_sort.th_sortable` for headers.

Constraints:

- Keyset cursor payload version stays `"v": 1` (`clarinet/utils/pagination.py:59`)
  — the new sort orders are additive; previously issued cursors remain valid.
- Tests must stay PostgreSQL + SQLite portable (patterns in
  `tests/integration/test_records_find_e2e_sort.py`: no UUID-ordering
  assertions; ISO date strings sort identically in both engines).
- Do not special-case the masked sentinel anywhere in the UI.
- The deployed `nir_ablation` stand runs an older clarinet pin (it renders
  the removed `^` join); reaching it requires a pin bump + redeploy
  downstream — out of scope.

## Goals / Non-Goals

**Goals:**

- The study/series cell is scannable when descriptions repeat: the date leads
  at a fixed width.
- The column sorts server-side with keyset-cursor safety, including the
  patient-level NULL zone.
- Both consuming pages get the behaviour from the one shared widget; page
  update arms stay generic.

**Non-Goals:**

- No new column, no locale date formatting (`format_dicom_date` at
  `pages/patients/detail.gleam:709` is for DICOM `YYYYMMDD` strings from PACS
  search — not applicable).
- No masking changes of any kind — what a non-superuser is shown stays
  exactly as today; the sort only has to agree with it (D33).
- No stand rollout (downstream pin bump).

## Decisions

Registered in `openspec/decisions.md` as D16–D20 (coined 2026-10-29) and
D33 (coined 2026-12-08 in PR #729 review).

### D16: Date-first ISO rendering of the study/series cell

- **Choice**: The study part renders as `2024-05-12 abdomen` — the ISO date
  leads at a fixed width so same-named studies ("abdomen") are told apart by
  scanning the leading dates down the column. Series part and the `" / "`
  join are unchanged; a record without a study keeps `-`.
- **Rationale**: `study.date` arrives ISO from Pydantic, so no formatting is
  needed; a leading fixed-width token is what makes the column scannable.
- **Alternative**: a separate date column — rejected: the table already has
  many columns and the shared cell is consumed by two pages.

### D17: `study_date` sort key with a STUDY_ALIAS join

- **Choice**: New `SortOrder` values `study_date_asc` / `study_date_desc`; new
  `_SortColumnKind.STUDY_ALIAS` with a per-query `aliased(Study)` outerjoin in
  `find_page` (mirrors `MODALITY_ALIAS`). `nullable=True` → NULLS LAST in both
  directions (patient-level records have no study), tie-break `Record.id ASC`
  — both already provided by the generic paths in `find_page` /
  `_keyset_where`. `extract_key` reads `r.study.date if r.study else None`.
- **Rationale**: reuses the proven alias-sort pattern instead of inventing a
  third mechanism; the generic nullable keyset branch already handles the
  NULL zone and `cast_cursor`.
- **Caveat**: same eager-load caveat as `MODALITY_ALIAS` — `extract_key`
  reads `r.study.date` from the relationship, so it depends on
  `selectinload(Record.study)` staying in `_build_criteria_query`; removing it
  would cause a `MissingGreenlet` in async context. Documented on the kind.

### D18: Keyset cursor stays v1

- **Choice**: The cursor payload version stays `"v": 1`. `date` values pass
  through the existing `_to_json_safe` fallback (`str(value)` →
  `"2025-06-01"`, `pagination.py:46`); decode via
  `cast_cursor=lambda raw: date.fromisoformat(raw)`.
- **Rationale**: additive sort orders must not invalidate previously issued
  cursors; ISO strings round-trip losslessly for a `date` column.

### D19: Frontend sort mirror

- **Choice**: ADT constructors `StudyDateAsc` / `StudyDateDesc` in
  `cache/bucket.gleam` (distinct cache-bucket keys come free via
  `key_to_topic`); header column key `"study_date"`. The pages'
  `ColumnHeaderClicked` arms are generic (`table_sort.next_sort` /
  `write_sort` — `pages/records/list.gleam:141`,
  `pages/patients/detail.gleam:297`) and need no changes.
- **Rationale**: `sort_to_backend_string` must emit exactly the backend
  strings, so the contract is pinned by tests on both sides
  (`sort_to_backend_string` test, `parse_sort` tests, pytest 422-before/200-after).

### D20: Masked rows show the 1976-01-01 sentinel

- **Choice**: Masked rows display `1976-01-01` as the leading date token; no
  UI special-casing anywhere.
- **Rationale**: it is the sanctioned masked value already shown by the
  Studies section (`entity_link.gleam:49`); a UI-side hide would leak that a
  date was suppressed.

### D33: The study_date sort orders and pages on the date the viewer is shown

- **Choice**: For non-superusers `find_page` sorts and keyset-pages on
  `CASE WHEN <the row's study date is masked> THEN MASKED_STUDY_DATE ELSE
  Study.date END`, and the cursor key of a masked row is the sentinel.
  Superusers keep the stored date. The predicate mirrors the date branch of
  `mask_record_patient_data` (anonymized patient, `mask_patient_data` record
  type, anonymized study) in a SQL form and an ORM form that sit side by
  side; the sentinel is defined once, as `MASKED_STUDY_DATE` in
  `clarinet/models/study.py`, and read by both the mask and the sort.
- **Rationale**: The cursor is plain base64 JSON and an ordering is itself a
  statement about stored values, so sorting on `Study.date` handed every
  non-superuser each masked study's real acquisition date — the quasi-identifier
  `mask_record_patient_data` exists to replace. The response path was never
  affected; only the sort bypassed the mask, contradicting D20.
- **Alternative**: encrypting the cursor payload for all sorts — hides the
  value but leaves the ordering, and it is a pagination-layer change rather
  than part of this one.
- **Alternative**: restricting the sort to superusers — drops the column
  order for non-superusers, who lose nothing by having masked rows ordered
  by id.
- **Consequence**: with masked rows present, a non-superuser's study-date
  order is not the stored order; masked rows cluster on `1976-01-01` in
  `Record.id` order. The other sorts share the cursor path and still carry
  stored keys (`patient_asc` / `patient_desc` carry the stored patient id);
  that predates this change and is out of scope.

## Risks / Trade-offs

- [Risk] `extract_key` hits `MissingGreenlet` if `selectinload(Record.study)`
  is removed from `_build_criteria_query` → Mitigation: the caveat is
  documented on `_SortColumnKind.STUDY_ALIAS` next to the existing
  `MODALITY_ALIAS` one, and the new integration tests fail loudly if the load
  disappears.
- [Risk] Sort-order tests break engine portability → Mitigation: assert on
  ISO date strings only (they sort temporally in both PostgreSQL and SQLite);
  no UUID-ordering assertions.
- [Trade-off] A masked row reads as a real 1976 date → accepted (D20); it is
  the value the rest of the UI already shows.
- [Risk] The SQL mask predicate and its ORM twin drift from
  `mask_record_patient_data` → Mitigation: one sentinel constant shared with
  the mask (D33); `TestStudyDateSortMasking` pages one row at a time and
  asserts every cursor key equals the date its row displays, over the masked,
  specialist-type, not-yet-anonymized and plain branches.
- [Trade-off] For non-superusers the column cannot order anonymized studies
  by real date → accepted (D33): that order is itself the leak.
- [Trade-off] The date arrives in every payload already, so Phase 1 ships no
  API change → intentional; the change is rendering + sorting only.

## Migration Plan

- No DB migration; additive Literal + spec entries only.
- Deploy is inert until a client sends the new sort values or a user sorts the
  column. Old cursors stay valid (D18).
- Rollback: revert the release; previously issued study-date cursors die with
  the reverted Literal (422 on use), which is acceptable for a UI-driven sort.

## Open Questions

None.
