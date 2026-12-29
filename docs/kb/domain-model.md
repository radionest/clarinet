---
type: Concept
title: Domain model
description: The Patient/Study/Series/Record hierarchy, what a RecordType declares, the record status lifecycle, and how record data, files and audit events hang off a record.
tags: [domain, records, dicom, lifecycle, rbac]
timestamp: 2026-07-27T11:57:23Z
---

Everything in Clarinet hangs off a four-level hierarchy borrowed from DICOM. A
**Record** is the unit of work: one typed, schema-validated piece of data that
somebody (or some pipeline task) produces about a patient, a study or a series.

```mermaid
erDiagram
    Patient ||--o{ Study : has
    Study ||--o{ Series : has
    Patient ||--o{ Record : "PATIENT level"
    Study ||--o{ Record : "STUDY level"
    Series ||--o{ Record : "SERIES level"
    RecordType ||--o{ Record : types
    Record ||--o{ RecordEvent : audits
```

Records may additionally form a tree among themselves through
`Record.parent_record_id`, independently of the DICOM hierarchy — a
self-referencing FK with **`ON DELETE CASCADE`**, so a DB-level delete removes
descendants rather than orphaning them. Parent existence (a missing parent
raises `RecordNotFoundError` → 404) and same-patient membership are validated
in `RecordService.create_record()` — a parent from another patient is rejected
with 422.

## Levels

| Level | Required | Expected `None` (convention — unenforced) |
|---|---|---|
| `PATIENT` | `patient_id` | `study_uid`, `series_uid` |
| `STUDY` | `patient_id`, `study_uid` | `series_uid` |
| `SERIES` | `patient_id`, `study_uid`, `series_uid` | — |

**Only the "Required" direction is enforced, and the repository does it** —
`RecordRepository.check_constraints` raises `RecordConstraintViolationError`
when a STUDY or SERIES record arrives without `study_uid`, or a SERIES record
without `series_uid`. Nothing rejects a PATIENT-level record that *also* carries
a `study_uid`.

A `@model_validator` of the same shape exists on `Record`
(`clarinet/models/record.py`), but **it never runs**: SQLModel skips Pydantic
validation for `table=True` models, and both creation paths build the row with
`Record(**payload.model_dump())` rather than `Record.model_validate(...)`. Do
not rely on it when adding a new creation path — bulk import, a backfill, a
fixture — put the check in the repository or perform it yourself.

`Patient.auto_id` is a unique non-PK integer, NOT NULL in the DB but typed
`int | None` in Python. `PatientRepository.create()` assigns it from a
monotonic counter (a PG sequence, or the `AutoIdCounter` row on SQLite);
explicit values advance the counter so they cannot collide. A bare
`session.add(Patient(...))` without `auto_id` raises `IntegrityError` at flush —
test code must supply one or use the factories. `Patient.anon_id` is derived
from it as `f"{settings.anon_id_prefix}_{auto_id}"`.

### Identifier forms and global search

`POST /api/search` (admin-gated, body `{"query": str, "limit"?: int}`) classifies
the query by its shape and resolves it exactly before any text search; response
is grouped `{patients, studies}` (a series hit returns its parent study):

| Query shape | Resolved as |
|---|---|
| `42` / `CLARINET_42` | `Patient.auto_id` → patient with studies |
| dotted UID (`2.25.…`, `1.2.840.…`) | `Study.anon_uid`, then `Series.anon_uid`, then raw study/series UID (a PACS may issue 2.25-rooted raw UIDs) |
| `CLARINET_ab12cd34` | per-study hash `sha256(f"{salt}:{study_uid}")[:hex_length]` — scanned only when `CLARINET_ANON_PER_STUDY_PATIENT_ID` is on |
| DICOM LO PatientID | exact `Patient.id` |
| anything else / no exact hit | ilike over patient `id` / `name` / `anon_name` |

## RecordType

A `RecordType` is the project's declaration of one kind of work. It names the
JSON Schema for the record's data, the role allowed to do it, the files it
consumes and produces, and optional 3D Slicer scripts. Projects declare record
types in TOML or Python — see [The clarinet_plan package](./plan-package.md).
The behavioural flags (`unique_by`, `shared_editing`, `editable`,
`max_records`, …) and their composition rules have their own page:
[RecordType flags and uniqueness](./record-types.md).

## Status lifecycle

```mermaid
stateDiagram-v2
    [*] --> preparing
    [*] --> pending
    preparing --> blocked : files missing or grid mismatch on exit
    preparing --> pending : files valid
    [*] --> blocked : created with required inputs missing or grid mismatch
    blocked --> pending : check-files finds files valid
    pending --> inwork
    inwork --> finished
    inwork --> failed
    finished --> pending : hard invalidation
    pending --> pause : administrative
    pause --> pending : administrative
```

`RecordStatus` has exactly these seven members.

Three statuses mean "not available for work", with distinct exit conditions:

| Status | Why unavailable | Who releases it |
|---|---|---|
| `preparing` | the system is preparing the record (prefill, file/context generation) | flow or pipeline, via an explicit status update |
| `blocked` | prerequisites not met — required input files, or a declared INPUT file whose grid no longer matches its reference | automatically, via check-files |
| `pause` | administrative decision | a human |

Contract details that bite:

- `preparing` exists to remove the race between prefill and a concurrent
  check-files call. `check_files` is a no-op for preparing records: no
  auto-unblock, no checksum scan, no file triggers.
- Creation-time auto-blocking is skipped for `preparing` records; their files
  are checked on exit instead.
- The explicit `preparing → pending` transition re-validates input files
  **before** writing any status. Invalid files land the record in `blocked`, so
  it is never observable as pending-with-invalid-files. `bulk_update_status`
  routes preparing records through the same re-validation path.
- Direct `preparing → inwork/finished` is rejected with 409 — a preparing record
  must exit through `pending`. Hard invalidation leaves `preparing` untouched
  (the reason is appended to `context_info`, the status unchanged — preparation
  owns the exit).
- `POST /records/{id}/check-files` auto-unblocks a `blocked` record when its
  files are present and grid-matched → `pending`.
- Neither `preparing` nor `blocked` records can be assigned or claimed, and
  `find_pending_by_user()` excludes both. Prefill is allowed on both; submit
  returns 409.

`@event.listens_for(Record.status, "set")` stamps `started_at` on `inwork` and
`finished_at` on `finished`.

## Record data vs context_info

`record.data` is the structured, schema-validated payload. Three write paths:

| Method | HTTP | Precondition | Result | Fires |
|---|---|---|---|---|
| submit | `POST /records/{id}/data` | any status except `blocked`, `preparing`, `finished` — in practice `inwork`, since claiming sets it | `finished`, or `failed` via `?status=failed` | `on_status()` |
| update | `PATCH /records/{id}/data` | finished | finished | `on_data_update()` |
| prefill | `POST`/`PUT`/`PATCH .../data/prefill` | pending / blocked / preparing | status unchanged | nothing |

`record.context_info` is a separate free-form markdown sidecar for
human-readable context — no schema, no triggers, not part of `data`. It is
served pre-sanitised as `context_info_html` (markdown → HTML → `nh3.clean`).
Anything machine-readable belongs in `data`; anything that should drive
behaviour belongs in `status`.

## Files

File definitions are normalised and shared: `FileDefinition` links to
`RecordType` through `RecordTypeFileLink` (carrying `role` — INPUT / OUTPUT /
INTERMEDIATE — and `required`) and to `Record` through `RecordFileLink`
(carrying `filename` and an optional `checksum`). Write through the ORM
relationship `file_links`; read metadata through the `file_registry` DTO.
`RecordRead.files` and `RecordRead.file_checksums` are deprecated.

Turning a definition into a path on disk is a separate concern with its own
safety contract: [Files and anonymization](./files-and-anonymization.md).

## Audit trail

`RecordService` appends a `RecordEvent` row after every mutation and **before**
dispatching RecordFlow, with kinds `created`, `status_changed`,
`data_submitted`, `data_updated`, `assigned`, `unassigned`, `failed`,
`invalidated`, `context_info_updated`, `files_cleared`, `deleted`. The actor is
the current user's UUID, or `None` when the request authenticated with
`X-Internal-Token` (pipeline workers, RecordFlow). `record_event.record_key` is
a denormalised record id with no FK, so a deleted record's history stays
correlatable. Prefill writes are deliberately not audited (high-volume system
noise). Machine markers such as claim/bulk/cascade go into `new_value.via`;
`reason` stays human text. The `deleted` kind carries a snapshot.

## Access control

`AuthorizedRecordDep` grants read access to superusers and to holders of the
record type's role; `MutableRecordDep` adds mutation for admins (`is_admin`),
the assigned user or an unassigned record (and bypasses the owner check when
`shared_editing` is set). Every record mutation goes through it — including
`/fail`, `/invalidate`, `/check-files` (it can unblock a record and fire
file-change flows) and, per target record, `PATCH /bulk/status`.
Assignment (`PATCH /api/records/{id}/user`) is stricter, since it decides who
the owner is and forces `inwork`: a non-admin may only claim for themselves an
unassigned `pending`/`inwork` record, even on a `shared_editing` type —
reassigning, or re-opening a finished record by assigning it, is admin-only.
*Creating* a record is a third rule (`check_record_type_role` on
`POST /api/records`): an admin — superuser **or** `admin` role — or a holder of
the type's role; a `role_name = NULL` type is admin-only. The create predicate
is a deliberate choice (it agrees with the other admin guard on that endpoint);
its mismatch with the read rule is unresolved: reads do not recognise the
`admin` role, so an `admin`-role non-superuser who lacks the type's role can
create a record it cannot read back. The Slicer record endpoints
(`/api/slicer/records/{id}/open|validate`) ship the record's context to the
caller's machine and use `AuthorizedRecordDep`.
Beyond roles, capabilities map roles to features in `settings.toml`
(`[role_capabilities]`); superusers and the built-in `admin` role hold every
capability implicitly. Non-superusers see patient identifiers masked by `mask_records`
(`clarinet/api/masking.py`) — but this is **not** an unconditional guarantee.
Masking is skipped when the patient has no `anon_name`, and when the record
type sets `mask_patient_data=False`, the deliberate opt-out for roles that need
real identifiers (every such access is audit-logged). Viewer launch URIs
(`GET /api/records/{id}/viewers*`) follow the same policy: they are built from
the caller's masked record, so a URI carries exactly the identifiers
`GET /api/records/{id}` returns to that user. `viewer_study_uids` /
`viewer_series_uids` are written by pipelines, so they may hold raw UIDs: a raw
entry is replaced by the anon UID of the matching study/series **of the
record's own patient**, a known anon UID is kept as-is, the record's own
study/series show what its top-level `study_uid` / `series_uid` show (raw until
the study is anonymized — the frontend opens the first entry), and anything
else is dropped. Writing the lists (`PATCH /api/records/{id}`) is admin-only:
for any other writer, whether an entry comes back kept or dropped would reveal
whether a study belongs to the record's patient.

An authenticated account with **no role** is meant to be entitled to nothing.
Accounts are created by an admin (`/api/user`); public self-registration
(`POST /api/auth/register`) answers 403 unless `registration_enabled` is set,
and an account made that way starts role-less. Record list/find endpoints
filter by role and single-record endpoints use `AuthorizedRecordDep`, but the
DICOMweb proxy (`/dicom-web/*`) has no per-record check — it reads straight
from the PACS — so its router uses `current_dicomweb_user`, the same gate as
`current_role_holder` (admin, or at least one role), whose passed
session-cookie verdict is reused for `session_cache_ttl_seconds`. With
`dicomweb_backend = "external"` images bypass that router entirely; nginx must
authorize them through `GET /api/auth/dicomweb-access`, which carries the same
gate (see `docs/orthanc-dicomweb-proxy.md`).

This is a per-router property, not a global guarantee: any router without its
own per-object authorization needs the same gate, because "authenticated" alone
is not an access level.
