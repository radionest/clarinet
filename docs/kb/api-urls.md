---
applies_to:
  - "tests/**"
  - "clarinet/api/routers/**"
---

# API URL Reference for Tests

URL constants live in `tests/utils/urls.py`. Status codes: 201 = POST create, 204 = DELETE/bulk, 200 = default.

**Rule:** All test files must use constants from `tests/utils/urls.py` — no hardcoded URL strings. New endpoints must have a matching constant added.

**Rule:** Every `skip`/`limit` endpoint (`PaginationParams`, `clarinet/api/dependencies.py`) defaults to `limit=100` and rejects `limit > 1000` with 422 — a client sends an explicit `limit`, and a probe row does not fit at the cap.

**Rule:** Endpoints that return 409 (business conflict) must declare `responses={409: {"description": "..."}}` in the decorator.

### Auth (`/api/auth`)

| URL | Method | Status | Description |
|---|---|---|---|
| `/api/auth/login` | POST | 200 | Login (fastapi-users). **400** bad credentials. **429** + `Retry-After` once the account as seen from this client IP (`login_max_failures_per_account`) or the client IP (`login_max_failures_per_ip`) hits its limit inside the `login_lockout_minutes` window — returned even for the correct password |
| `/api/auth/logout` | POST | 200 | Logout |
| `/api/auth/register` | POST | 201 | Public self-registration. **403** unless `settings.registration_enabled` (default `False`); the new account has no roles |
| `/api/auth/dicomweb-access` | GET | 200 | nginx `auth_request` target for `dicomweb_backend = "external"`: same gate as the `/dicom-web` router (`current_role_holder`: admin or ≥1 role), but checked against the DB on every call — the router's `current_dicomweb_user` reuses a passed cookie for `session_cache_ttl_seconds`. **401** no session, **403** role-less account |
| `/api/auth/me` | GET | 200 | Current user info |
| `/api/auth/session/validate` | GET | 200 | Validate session |
| `/api/auth/session/refresh` | POST | 200 | Refresh session. **401** no cookie, unknown or concurrently deleted session |
| `/api/auth/sessions/active` | GET | 200 | List active sessions |
| `/api/auth/sessions/{token_preview}` | DELETE | 200 | Revoke session. **404** session not found. **409**: multiple sessions match this preview |

### Users (`/api/user`)

| URL | Method | Status | Description |
|---|---|---|---|
| `/api/user` | GET | 200 | List users |
| `/api/user` | POST | 201 | Create user. **409**: a user with this email already exists |
| `/api/user/me` | GET | 200 | Current user detail |
| `/api/user/me/roles` | GET | 200 | Current user roles |
| `/api/user/roles` | POST | 201 | Create role. **409**: name taken |
| `/api/user/roles/{role_name}` | GET | 200 | Role details |
| `/api/user/{user_id}` | GET | 200 | Get user |
| `/api/user/{user_id}` | PUT | 200 | Update user. A `password` in the body revokes all of that user's sessions — including the caller's own when admins change their own password (next request → **401**). **422** for a `password` outside the 8-18 bounds (same as `UserCreate`) |
| `/api/user/{user_id}` | DELETE | 204 | Delete user |
| `/api/user/{user_id}/roles` | GET | 200 | User roles |
| `/api/user/{user_id}/roles/{role_name}` | POST | 200 | Add role. **409**: the user already has it |
| `/api/user/{user_id}/roles/{role_name}` | DELETE | 200 | Remove role |
| `/api/user/{user_id}/activate` | POST | 200 | Activate user |
| `/api/user/{user_id}/deactivate` | POST | 200 | Deactivate user |

### Records (`/api/records`)

| URL | Method | Status | Description |
|---|---|---|---|
| `/api/records` | POST | 201 | Create record. Auth: admin, or a holder of the record type's role (`role_name = NULL` → admin-only); response masked per record masking policy. **403**: caller lacks the type's role, or a non-admin caller set `clarinet_storage_path` (admin-only per-record storage-root override). **409**: `RECORD_LIMIT_REACHED`, `UNIQUE_PER_USER`, `PARENT_REQUIRED` (record_type with `parent_required=True` and no `parent_record_id` in payload), or a level/UID mismatch — a `STUDY`/`SERIES`-level type without `study_uid`, a `SERIES`-level one without `series_uid` (`detail` only, no `code`). `user_id` is inherited from the parent only when RecordType has `inherit_user_from_parent=True` |
| `/api/records/find` | POST | 200 | Search records (cursor pagination, returns RecordPage); opt-in `include_total` → exact `total` |
| `/api/records/find/random` | POST | 200 | Find random record matching filters (RecordRead or null) |
| `/api/records/available_types` | GET | 200 | Available record types for user |
| `/api/records/claim-next?record_type_name=` | POST | 200 | Claim a random unassigned `pending` record of the given type from the pool (role-scoped, `unique_by`-aware): assigns it to the caller + sets `inwork`. **404** when no claimable record of that type. **409**: `unique_by` violated. Powers the dashboard "take a task" button |
| `/api/records/filter-options` | POST | 200 | Distinct patient/record_type/user values for filter dropdowns (RBAC-scoped; body filters ignored) |
| `/api/records/bulk/status` | PATCH | 204 | Bulk status update. Non-superusers need the type's role and `MutableRecordDep` rights on every target, else **403**. **409** for non-superusers when any target record is finished and its type locks submitted records (`editable=False` or expired `edit_window_days`); **409** when any target is `preparing` and the new status is `inwork`/`finished`. Preparing → pending re-validates files per record (may land in `blocked`) |
| `/api/records/{id}` | GET | 200 | Get record |
| `/api/records/{id}` | PATCH | 200 | Partial update (`viewer_study_uids`, `viewer_series_uids`, ≤1000 entries each); empty body is a no-op read. Auth: `MutableRecordDep` (admin/owner/unassigned/`shared_editing`); a non-empty body additionally needs an admin (**403** otherwise — pipelines write the lists with the service token); response masked per record masking policy |
| `/api/records/{id}/schema` | GET | 200 | Hydrated JSON Schema (x-options → oneOf) |
| `/api/records/{id}/status` | PATCH | 200 | Update status. **409** for non-superusers when the record is finished and its type locks submitted records; **409** on `preparing` → `inwork`/`finished` (must exit via `pending`). Preparing → pending re-validates files (may land in `blocked`) |
| `/api/records/{id}/user` | PATCH | 200 | Assign user. Auth: `AuthorizedRecordDep` (a non-superuser admin still needs the type's role), then admins assign anyone; a non-admin may only assign **themselves** to an unassigned `pending`/`inwork` record (frontend auto-assign on open), else **403**. **409**: `UNIQUE_PER_USER` — the type has `unique_by` and the user already holds a matching record |
| `/api/records/{id}/context-info` | PATCH | 200 | Replace context_info (markdown). Body: `{"context_info": str \| null}`. Auth: `MutableRecordDep` (admin/owner/unassigned/`shared_editing`) |
| `/api/records/{id}/data` | POST | 200 | Submit data. **409** on an invalid `?status=`, when the record is `blocked`, `preparing`, or already `finished`, or when a declared OUTPUT file's grid does not conform to its reference (`on_grid_mismatch`; see `clarinet/services/grid_policy.py`; body carries `code=GRID_MISMATCH`) — this endpoint defaults to `status=finished`, so it is a submission and is guarded the same as `/submit`. **422** when a declared INPUT file's grid no longer matches its reference (re-validated at submit time, not just at creation/check-files; body carries `code=GRID_MISMATCH`, which a plain missing-input 422 does not; skipped along with the OUTPUT check for `?status=failed`), or (finished submissions only) when an OUTPUT `FileDefinition.pattern` cannot be safely rendered for this record — the pre-check runs before the submission is persisted, and a backstop in the post-submit checksum scan can also reject after the data commits; detail names the file definition |
| `/api/records/{id}/data` | PATCH | 200 | Update data. **409** when the record is not `finished` (use POST to submit), for non-superusers when the type locks submitted records (`editable=False` or expired `edit_window_days`), or on the same OUTPUT grid-conformance check (`code=GRID_MISMATCH`) — including its `delete` action, which is armed on this metadata-only edit by design (accepted hazard, not a bug); a successful `conform` repair re-syncs stored output checksums and fires file-change triggers |
| `/api/records/{id}/data/prefill` | POST | 200 | Prefill data. **409** when data already exists (use PUT/PATCH), or the record status does not allow prefill. Allowed statuses: `pending`/`blocked`/`preparing` |
| `/api/records/{id}/data/prefill` | PUT | 200 | Replace prefill data. **409** when the record status does not allow prefill. Allowed statuses: `pending`/`blocked`/`preparing` |
| `/api/records/{id}/data/prefill` | PATCH | 200 | Merge into prefill data. **409** when the record status does not allow prefill. Allowed statuses: `pending`/`blocked`/`preparing` |
| `/api/records/{id}/submit` | POST | 200 | Submit + run `slicer_result_validator` if configured; merges `__execResult` into data on save. **409** when the record is `blocked`, `preparing`, or already `finished`, or when a declared OUTPUT file's grid does not conform to its reference (`on_grid_mismatch`; see `clarinet/services/grid_policy.py`; `code=GRID_MISMATCH`). **422** when a declared INPUT file's grid no longer matches its reference (re-validated at submit time, not just at creation/check-files; `code=GRID_MISMATCH`), and the same unsafe-OUTPUT-path rejection as POST `/data` |
| `/api/records/{id}/submit` | PATCH | 200 | Re-submit a finished record (same Slicer-validator + `__execResult` merge as POST). **409** for non-superusers when the type locks submitted records, or on the same OUTPUT grid-conformance check as POST (`code=GRID_MISMATCH`); a successful `conform` repair re-syncs stored output checksums and fires file-change triggers |
| `/api/records/{id}/validate-files` | POST | 200 | Validate files. Read-only: INPUT verdicts as at creation/check-files, plus a dry run of the OUTPUT guard — every declared OUTPUT grid pair present on disk that a submission would reject or delete is reported as `grid_mismatch` naming the action and reason; a pair `conform` would repair passes; nothing is repaired or deleted. **500** when an OUTPUT `FileDefinition.pattern` cannot be safely resolved, as on check-files |
| `/api/records/{id}/check-files` | POST | 200 | Check files. Auth: `MutableRecordDep` — it writes (auto-unblock, checksums, output links, file-change triggers). **500** when an OUTPUT `FileDefinition.pattern` cannot be safely resolved — the checksum scan raises first, and on this endpoint nothing was submitted, so it is a server-side config fault. A **422** is also declared for the same condition detected later, while registering output links, but that branch is unreachable in practice (anything present in `checksums` already rendered safely) and is kept only as a backstop; its detail names the file definition and never echoes the offending value |
| `/api/records/{id}/output-files/{name}` | GET | 200 | Download a single OUTPUT file by `FileDefinition.name` (404 if not defined or not on disk). Auth: `AuthorizedRecordDep` |
| `/api/records/{id}/fail` | POST | 200 | Manually fail record. Auth: `MutableRecordDep`. **409**: whitespace-only reason, or status not `pending`/`inwork` |
| `/api/records/{id}/invalidate` | POST | 200 | Invalidate record. Auth: `MutableRecordDep`. Hard mode: **409** for non-superusers when the record is finished and its type locks submitted records |
| `/api/records/{id}/events` | GET | 200 | Audit trail (RecordEvent), oldest first; `actor_id=null` = system action. Auth: `AuthorizedRecordDep` |
| `/api/records/{id}/runs` | GET | 200 | Pipeline task runs for this record, newest first. Auth: `AuthorizedRecordDep`; patient/study/series ids masked per record masking policy |
| `/api/records/{id}/viewers` | GET | 200 | List viewer URIs for all enabled viewers; patient/study/series ids in the URIs masked per record masking policy |
| `/api/records/{id}/viewers/{name}` | GET | 200 | Get viewer URI for a specific viewer; patient/study/series ids in the URI masked per record masking policy |

### Record Types (`/api/records/types`)

| URL | Method | Status | Description |
|---|---|---|---|
| `/api/records/types` | GET | 200 | List types |
| `/api/records/types` | POST | 201 | Create type. **409**: name taken, or a `file_registry` entry that — merged with the row-level fields of the stored `FileDefinition` it names — declares something this type cannot satisfy (e.g. binds a guarded file without its `grid_conform_to` reference) |
| `/api/records/types/find` | POST | 200 | Search types |
| `/api/records/types/{name}` | GET | 200 | Get type |
| `/api/records/types/{name}` | PATCH | 200 | Update type. **409**: the merged effective state violates a declaration constraint (output-path uniqueness, grid conformance); `file_registry` entries are merged with their stored rows first, as on POST |
| `/api/records/types/{name}` | DELETE | 204 | Delete type |

### Patients, Studies, Series (`/api`)

| URL | Method | Status | Description |
|---|---|---|---|
| `/api/patients` | GET | 200 | List patients |
| `/api/patients` | POST | 201 | Add patient. **422**: malformed `patient_id` (`code=INVALID_PATIENT_IDENTIFIER`) |
| `/api/patients/{id}` | GET | 200 | Patient details. **422**: malformed path id |
| `/api/patients/{id}` | DELETE | 204 | Delete patient. **422**: malformed path id |
| `/api/patients/{id}/anonymize` | POST | 200 | Anonymize patient. **422**: malformed path id |
| `/api/patients/{id}/file-events` | POST | 200 | Notify file changes for patient. **422**: malformed path id |
| `/api/studies` | GET | 200 | List studies |
| `/api/studies` | POST | 201 | Add study. **422**: malformed `patient_id` |
| `/api/studies/{uid}` | GET | 200 | Study details |
| `/api/studies/{uid}` | DELETE | 204 | Delete study |
| `/api/studies/{uid}/series` | GET | 200 | Study series |
| `/api/studies/{uid}/add_anonymized` | POST | 200 | Add anonymized study |
| `/api/series` | GET | 200 | List series |
| `/api/series` | POST | 201 | Add series |
| `/api/series/random` | GET | 200 | Random series |
| `/api/series/find` | POST | 200 | Search series |
| `/api/series/{uid}` | GET | 200 | Series details |
| `/api/series/{uid}/add_anonymized` | POST | 200 | Add anonymized series |
| `/api/search` | POST | 200 | Global search by any identifier (admin) |

### Admin (`/api/admin`)

| URL | Method | Status | Description |
|---|---|---|---|
| `/api/admin/stats` | GET | 200 | Admin stats |
| `/api/admin/online-users` | GET | 200 | Ids of users online now (≥1 session valid within `session_idle_timeout_minutes`); feeds role-matrix presence dots. SSE `presence` events deliver live deltas |
| `/api/admin/records/{id}` | DELETE | 200 | Cascade-delete record + descendants + output files (admin; 409 if any inwork) |
| `/api/admin/records/{id}/assign` | PATCH | 200 | Admin assign record. **409**: `UNIQUE_PER_USER`, as on `PATCH /api/records/{id}/user` |
| `/api/admin/records/{id}/status` | PATCH | 200 | Admin set record status. **409** on `preparing` → `inwork`/`finished`; the admin path bypasses the edit lock |
| `/api/admin/records/{id}/user` | DELETE | 200 | Admin unassign record user |
| `/api/admin/records/{id}/output-files` | DELETE | 200 | Clear output files (admin). **409** on a `finished` record |
| `/api/admin/records/events` | GET | 200 | Global record audit feed, newest first (admin). Filters: `kind`, `actor_id`, `patient_id` (events of the patient's current records), `record_type_name` (events of records of that type), `since` + pagination. `actor_name` (email) resolved server-side |
| `/api/admin/records/events/deleted` | GET | 200 | Audit events of deleted records (snapshot in `old_value`), newest first |
| `/api/admin/record-types/stats` | GET | 200 | Record type stats |
| `/api/admin/reports` | GET | 200 | List custom SQL reports (`*.sql` from `settings.reports_path`) |
| `/api/admin/reports/{name}/download?format=csv\|xlsx` | GET | 200 | Download report as CSV or XLSX (default: csv) |
| `/api/admin/quarto-reports` | GET | 200 | List Quarto report templates (`*.qmd` from `settings.quarto_reports_path`) |
| `/api/admin/quarto-reports/{name}/render` | POST | 202 | Start background render. Body `{"formats":["docx","pdf"]}`; returns the pending render state (with `render_id`). Files declared in front matter under `clarinet.stage` (paths relative to the .qmd) are staged flat into the render dir so a chunk can import a project helper module + its deps; a missing stage file is logged, not fatal (unlike `clarinet.data`). **404** template or a declared `clarinet.data` SQL report is unknown. **422** empty `formats`. **503** quarto CLI not installed |
| `/api/admin/quarto-reports/{name}/renders/{render_id}/status` | GET | 200 | Poll the render status sidecar. **404** render unknown |
| `/api/admin/quarto-reports/{name}/renders/{render_id}/download?format=docx\|pdf` | GET | 200 | Download the rendered file. **409** render not finished. **404** render unknown |

### DICOM (`/api/dicom`)

| URL | Method | Status | Description |
|---|---|---|---|
| `/api/dicom/patient/{id}/studies` | GET | 200 | PACS patient studies. **409**: PACS unreachable or refused the association |
| `/api/dicom/import-study` | POST | 200 | Import study from PACS. **409**: the same association failure, or the study or one of its series already exists locally |
| `/api/dicom/studies/{uid}/anonymize` | POST | 200 | Anonymize study (sync). 202 in `?background=true` mode (requires `anonymize-study` Record). 404 in background mode without that Record |

### Pipelines (`/api/pipelines`)

| URL | Method | Status | Description |
|---|---|---|---|
| `/api/pipelines/{name}/definition` | GET | 200 | Pipeline definition |
| `/api/pipelines/sync` | POST | 200 | Sync definitions (AdminUserDep — writes to the DB; **401** unauthenticated) |
| `/api/pipelines/runs` | POST | 201 | Create task run audit row (AdminUserDep; AuditMiddleware service token resolves to admin). Idempotent on duplicate id; `''` patient/study/series ids normalized to NULL |
| `/api/pipelines/runs` | GET | 200 | List runs, filters: `status`, `task_name`, `record_id`, `patient_id`, `since` (started_at lower bound) + pagination (AdminUserDep); ordered `started_at DESC, id DESC`; `''` patient_id filter treated as absent |
| `/api/pipelines/runs/{task_id}` | GET | 200 | Get single run (AdminUserDep) |
| `/api/pipelines/runs/{task_id}` | PATCH | 200 | Record terminal status (AdminUserDep); late `retrying` after a terminal status is ignored |
| `/api/pipelines/fingerprint` | GET | 200 | Version fingerprint (clarinet version + plan/ hash); no auth, worker-facing — workers compare against their own to detect stale code |

### Workflow visualization (`/api/admin/workflow`)

Admin-only (`AdminUserDep`). 503 when `recordflow_enabled=False`.

| URL | Method | Status | Description |
|---|---|---|---|
| `/api/admin/workflow/graph?record_id=&expanded=&scope=` | GET | 200 | Workflow graph. `scope=schema` (default) — project-wide graph; firings populated when `record_id` is set. `scope=instance` — subgraph centered on `record_id`'s record_type (parents + children + glue); requires `record_id` (422 otherwise) |
| `/api/admin/workflow/dry-run` | POST | 200 | Plan a trigger; returns `{plan, digest}`. Body: `{record_id, trigger_kind, status_override?}` |
| `/api/admin/workflow/fire` | POST | 200 | Execute trigger after digest match (409 on mismatch). Body: `{record_id, trigger_kind, status_override?, plan_digest}` |
| `/api/admin/workflow/dispatch-dry-run` | POST | 200 | Plan a direct enqueue of one `call:*` or `pipeline:*` node; returns `{preview, digest}`. 404 if node unknown, 422 if node kind is not dispatchable. Body: `{node_id, record_id}` |
| `/api/admin/workflow/dispatch` | POST | 200 | Enqueue the planned action into TaskIQ after digest match (409 on mismatch / replay). Returns `{preview, task_id}`. Body: `{node_id, record_id, plan_digest}` |

### Slicer (`/api/slicer`)

| URL | Method | Status | Description |
|---|---|---|---|
| `/api/slicer/exec` | POST | 200 | Execute script |
| `/api/slicer/exec/raw` | POST | 200 | Execute raw script |
| `/api/slicer/ping` | GET | 200 | Ping Slicer |
| `/api/slicer/clear` | POST | 200 | Clear scene |
| `/api/slicer/records/{id}/open` | POST | 200 | Open record in Slicer. Auth: `AuthorizedRecordDep` — the context carries patient identifiers and file paths and is sent to a Slicer at the caller's IP. **403** other role / NULL-role record |
| `/api/slicer/records/{id}/validate` | POST | 200 | Validate in Slicer. Auth: `AuthorizedRecordDep` (same reason) |

**Optional per-client storage override** — the storage prefix visible to the user's Slicer. Honored by `/slicer/records/{id}/open`, `/slicer/records/{id}/validate`, and `/records/{id}/submit` (POST and PATCH). Two transports, read header-first: the `X-Clarinet-Storage-Path-Client` header is sent only by the frontend's own HTTP client (Slicer open/validate and a regular `/submit`); the formosh web component on an editable form with a `slicer_result_validator` passes no custom headers and relies on the cookie fallback, URL-decoded with `unquote` once. The cookie name is per-deployment (`storage_cookie_name_for_base_path` in `dependencies.py`): a root deployment reads `clarinet_storage_path_client`; a sub-path deployment reads only `clarinet_storage_path_client_<lowercase hex of its base path>` and never the root `Path=/` cookie — the `Cookie` header carries no `Path` attribute and same-name cookies resolve last-wins server-side, so a shared name would hand the sub-path deployment the root value. Both transports are written by the frontend from the `/settings` page's per-project `localStorage` and re-synced at startup from path-scoped `localStorage` (`sync_cookie_from_local_storage` in the SPA `init`). When absent, blank, or rejected, the dependency returns `None` and `build_slicer_context_async` uses `settings.storage_path_client` (legacy global); when that is unset too, server paths reach Slicer untranslated. Consumed via `ClientStoragePathDep` in `dependencies.py`.

### DICOMweb (`/dicom-web`)

Router-level `current_dicomweb_user` (same gate as `current_role_holder`): **403** for an authenticated account with no role (admins pass). A passed session cookie is reused for `session_cache_ttl_seconds`, so a revocation reaches `/dicom-web` up to that late.

| URL | Method | Status | Description |
|---|---|---|---|
| `/dicom-web/studies` | GET | 200 | QIDO-RS search studies |
| `/dicom-web/studies/{uid}/metadata` | GET | 200 | WADO-RS study metadata |
| `/dicom-web/studies/{uid}/series` | GET | 200 | QIDO-RS search series |
| `/dicom-web/studies/{uid}/series/{uid}/instances` | GET | 200 | QIDO-RS instances |
| `/dicom-web/studies/{uid}/series/{uid}/metadata` | GET | 200 | WADO-RS series metadata |
| `/dicom-web/.../instances/{uid}/frames/{f}` | GET | 200 | WADO-RS pixel data |
| `/dicom-web/studies/{uid}/series/{uid}/archive` | GET | 200 | Download series as ZIP |
| `/dicom-web/preload` | POST | 200 | Start multi-study preload. Body `{"study_uids": [...]}` (1–20 UIDs). **422**: empty/oversized list |
| `/dicom-web/preload/progress/{task_id}` | GET | 200 | Poll preload progress (`starting`/`fetching`/`ready`/`error`/`not_found`) |

### SSE (`/api/events`)

Mounted under `/api`, conditional on `settings.sse_enabled`. Cookie auth via `CurrentUserDep`.

| URL | Method | Status | Description |
|---|---|---|---|
| `/api/events` | GET | 200 | Server-Sent Events stream (`text/event-stream`) of entity / task-progress events. Server-push only (client sends nothing). Frames: `entity`, `task_progress`, `ping`, `auth_expired`. **401** without a valid session cookie. **503** when `sse_enabled=False` or the bus is not initialised |
