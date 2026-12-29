---
applies_to:
  - "clarinet/repositories/**"
  - "clarinet/repositories/record_repository.py"
  - "clarinet/repositories/record_type_repository.py"
---

# Repositories Guide

Deep reference: [Persistence conventions](../../docs/kb/persistence.md).

## Base Repository API

`BaseRepository[ModelT]` (generic, in `base.py`) provides:

| Method | Returns | On not found |
|--------|---------|-------------|
| `get(id)` | `ModelT` | raises `EntityNotFoundError` |
| `get_optional(id)` | `ModelT \| None` | returns `None` |
| `get_by(**filters)` | `ModelT \| None` | returns `None` |
| `exists(**filters)` | `bool` | returns `False` |
| `get_all(skip, limit, **filters)` | `Sequence[ModelT]` | empty list |
| `list_all(**filters)` | `Sequence[ModelT]` | empty list |
| `count(**filters)` | `int` | `0` |
| `create(entity)` | `ModelT` | — (flushes + refreshes, no commit) |
| `create_many(entities)` | `list[ModelT]` | — (flushes + refreshes, no commit) |
| `update(entity, update_data, options=)` | `ModelT` | — |
| `delete(entity)` | `None` | — |
| `delete_by_id(id)` | `bool` | returns `False` |

Also: `build_query()`, `execute_query(query)`, `refresh(entity)`.

## Domain Exceptions Only

Repositories raise exceptions from `clarinet.exceptions.domain`:

| Category | Exceptions |
|---|---|
| Not found | `EntityNotFoundError`, `UserNotFoundError`, `PatientNotFoundError`, `StudyNotFoundError`, `SeriesNotFoundError`, `RecordNotFoundError`, `RecordTypeNotFoundError`, `RoleNotFoundError` |
| Already exists | `EntityAlreadyExistsError`, `UserAlreadyExistsError`, `PatientAlreadyExistsError`, `RecordAlreadyExistsError`, etc. |
| Auth | `AuthenticationError`, `AuthorizationError`, `InvalidCredentialsError` |
| Business rules | `BusinessRuleViolationError`, `RecordConstraintViolationError`, `AlreadyAnonymizedError` |
| DB | `DatabaseError`, `DatabaseIntegrityError` |
| File/Storage | `StorageError`, `FileNotFoundError`, `FileSchemaError` |

**NEVER** import from `clarinet.exceptions.http` in repositories — that's API layer only.
Exception handlers in `clarinet/api/exception_handlers.py` convert domain → HTTP.

## NULL Comparison

**Prefer:** `col(Record.user_id).is_(None)` / `.is_not(None)`
**Also correct:** `Record.user_id == None` compiles to `IS NULL`, but trips ruff `E711` and hides the intent

## RecordSearchCriteria (record_repository.py)

Special sentinel values for `anon_series_uid` / `anon_study_uid`:
- `"Null"` → `WHERE col.is_(None)` (find un-anonymized)
- `"*"` → `WHERE col.is_not(None)` (find anonymized)
- `None` → no filter applied

Other fields: `status`, `name` (record_type), `user_id`, `wo_user` (unassigned),
`parent_record_id` (filter by parent), `random_one`, `data_queries: list[RecordFindResult]` (JSON field queries with operators).

Specialized methods, invalidation, PatientRepository auto_id: `docs/kb/record-repo.md` (read when editing record repos).

## Eager Loading

Use `selectinload()` to avoid N+1. Nested loading for deep relations:
```python
selectinload(Patient.studies).selectinload(Study.series)
```

### FileDefinition Eager Loading

All `RecordType` queries must eagerly load file links:
```python
selectinload(RecordType.file_links).selectinload(RecordTypeFileLink.file_definition)
```
- `RecordTypeRepository`: `_file_links_eager_load()` helper, applied to `get()`, `get_all()`, `list_all()`, `find()`
- `RecordRepository`: `_record_type_with_files()` helper chains through `Record.record_type`
- `RecordRepository`: `_record_file_links_eager_load()` helper for `Record.file_links → FileDefinition`
- `FileDefinitionRepository`: `get_or_create()`, `bulk_upsert()` for M2M link management; `get_by_names()` for the API's partial-entry merge (`RecordTypeService._merge_with_stored`)

### BaseRepository.update() and Relationships

`BaseRepository.update()` accepts an optional `options` parameter for eager loading:
```python
await repo.update(entity, data, options=[selectinload(Model.relationship)])
```

Without `options`, `update()` uses `session.refresh()` which does NOT load relationships.
Accessing a relationship after plain `update()` raises a lazy-load error in async contexts
(`MissingGreenlet`, or `StatementError` wrapping it on sqlite under SQLAlchemy 2.1).

Alternatives when you don't use `options`:
- Re-fetch via `repo.get()` (if the repo overrides `get()` with eager loading)
- Use domain-specific methods like `update_status()`, `update_data()` that handle this internally

### M2M Link Lifecycle

Pattern for updating M2M relationships (e.g. `file_links` on RecordType) —
reference implementation `clarinet/utils/file_link_sync.py`:
1. Clear the loaded collection → `parent.links = []` → `session.flush()`. The
   relationship carries `delete-orphan` (SQLModel `Relationship(cascade_delete=True)`
   = `cascade="all, delete-orphan"`), so the flush deletes the orphaned rows.
   Flush them on their own: a same-PK delete + insert inside one flush is
   "row-switched" into an UPDATE of the old row
2. Build new link objects → `parent.links.append(link)` each (save-update cascade
   adds them to the session with the parent set); pass the related object too
   (`file_definition=fd`) so the in-memory graph is complete without a lazy load
3. `session.commit()`
4. Re-fetch parent with `selectinload` (via `repo.get()` or `update(options=...)`).
   This fills only attributes that are unloaded or expired — a collection the
   session already holds comes back as-is, which is why steps 1–2 must leave it
   correct

Never `session.delete(link)` + `session.add(new_link)` around a loaded collection:
the deleted links stay in the collection, so assigning the new list fires their
remove events, whose backref cascade runs `list.remove()` on the *new*
collection — pydantic's value-based `__eq__` on link models matches the fresh
link with identical columns and drops it. The DB is right, the in-memory
collection (and any response served from the identity map) is empty (#567).

## N+1 Prevention

For aggregate queries, batch-fetch related entities:
```python
names = [name for name, _ in rows]
types = await session.execute(select(RecordType).where(RecordType.name.in_(names)))
type_map = {rt.name: rt for rt in types.scalars()}
```

## RecordRepository & RecordTypeRepository — Specialized Methods

## RecordRepository Methods

Beyond `BaseRepository`, `RecordRepository` has:

### Read / fetch

| Method | Description |
|---|---|
| `get_with_record_type(id)` | Eager-loads `record_type` |
| `get_with_relations(id, *, lock=False)` | Eager-loads patient, study, series, record_type, file_links. `lock=True` adds `SELECT ... FOR UPDATE` |
| `get_all_with_relations(skip, limit)` | All records with full eager load |
| `get_all_for_user_roles(role_names, skip, limit)` | Records whose `RecordType.role_name` ∈ roles (NULL excluded — superuser-only) |
| `find_by_user(user_id, ...)` | Records for specific user |
| `find_pending_by_user(user_id)` | Pending/inwork records |
| `find_by_criteria(criteria)` | Complex search via `RecordSearchCriteria` (legacy, offset pagination) |
| `find_page(criteria, *, cursor, limit, sort, include_total=False)` | Cursor-based keyset pagination via `RecordSearchCriteria`; `include_total=True` adds an exact `total` to the result (default off, extra count query) |
| `find_random(criteria, *, for_update=False)` | Single random record (`ORDER BY random() LIMIT 1`) matching criteria. `for_update=True` adds `FOR UPDATE OF record SKIP LOCKED` (PG) so concurrent claim-from-pool callers can't select the same row (no-op on SQLite) |
| `get_viewer_anon_uids(uids, patient_ids)` | `{patient_id: {uid: anon_uid}}` for masking the viewer lists. A raw UID resolves only for its own patient (else writing a foreign raw UID leaks its anon UID); a known anon UID maps to itself for every patient (else keep/drop reveals which studies share a patient). UIDs with no anon counterpart are absent. Queries in `_VIEWER_UID_CHUNK` batches (asyncpg bind-param cap) |
| `get_record_type(name, *, with_files=True)` | RecordType by name with `file_links` eagerly loaded (raises `RecordTypeNotFoundError`). `with_files=False` → `session.get` by PK (identity-map hit, no eager `file_links` — scalars only) |

### Mutations

| Method | Description |
|---|---|
| `create_with_relations(record)` | Create with eager load after commit |
| `update_status(id, status)` | Status transition with validation |
| `update_data(id, data, new_status)` | Update data and optionally status |
| `update_fields(record_id, update_data)` | Update arbitrary fields from a dict |
| `set_files(record, matched_files)` | Create `RecordFileLink` rows; builds fd_map internally from eager-loaded `record_type.file_links` |
| `add_file_links(record, matched_files)` | Additive `set_files`: creates links only for unlinked definitions (DB-dedupe via SELECT), existing links/checksums untouched; appends to `record.file_links` in memory. Returns links created; PK race vs concurrent writer → rollback + in-place reload, returns 0 |
| `update_checksums(record, checksums)` | Update checksum on existing `RecordFileLink` rows (keys: `name` for singular, `name:filename` for collections) |
| `delete_output_file_links(record)` | Single SQL `DELETE` of OUTPUT file links (race-safe vs concurrent pipeline writers) |
| `assign_user(id, user_id)` | Assign record to user |
| `unassign_user(id)` | Remove user; inwork -> pending |
| `ensure_user_assigned(id, user_id)` | Assign user only if record has no user yet |
| `claim_record(id, user_id)` | Claim unassigned record |
| `bulk_update_status(ids, status)` | Batch status update |
| `fail_record(id, reason)` | `status -> failed` + appends `"Manually failed: {reason}"` to `context_info` |

### Cascade delete

| Method | Description |
|---|---|
| `collect_descendants(root_id, *, for_update=False)` | BFS-collect root + descendants with full eager load. `for_update=True` locks the whole subtree |
| `delete_records(record_ids, *, commit=True)` | Bulk SQL `DELETE` (relies on FK `ON DELETE CASCADE` for both `RecordFileLink` and `parent_record_id`). `commit=False` keeps the txn / locks open for the caller |

### Validation / counters

| Method | Description |
|---|---|
| `check_constraints(record_type_name, series_uid, study_uid, patient_id=, user_id=, parent_record_id=)` | Validate RecordType constraints: level-UID consistency, parent_required, max_records, and (when `patient_id` is given) `unique_by` via `ensure_unique_by` |
| `ensure_unique_by(record_type, *, user_id, parent_record_id, patient_id, study_uid, series_uid, exclude_record_id=None)` | Raise `RecordUniquePerUserError` if another record already matches on every selected `unique_by` partition in this DICOM-level context; no-op when `unique_by` is `None`. **Bound-tuple rule**: skipped entirely when `"user"` is a selected partition and `user_id` is `None` — an unassigned record's user axis isn't evaluable yet, so pools stay creatable; the check closes at claim/assign time via this same method with `user_id` bound. A `{"parent"}`-only type has no such gap and dedupes at creation. `exclude_record_id` excludes the record under evaluation from the match count — required at assignment time (`RecordService._check_unique_by`, used by assign/claim/submit-auto-assign) since the candidate row already exists; creation-time callers (`check_constraints`, and `RecordService.create_record`'s parent user_id-inheritance re-check) omit it since the row doesn't exist yet |
| `count_by_type_and_context(record_type_name, patient_id, study_uid, series_uid, level)` | Count records matching type at the given DicomQueryLevel context (PATIENT → patient_id, STUDY → study_uid, SERIES → series_uid) |
| `get_available_type_counts(user_id, exclude_unique_violations=False)` | Dict of available RecordType -> count (batch-loaded to avoid N+1); `exclude_unique_violations=True` drops unassigned records that would violate `unique_by` for this user |
| `count_available_pending_for_user(user_id, role_names)` | Count of claimable records (pending + unassigned, role-scoped, `unique_by`-aware via `_unique_by_violation_filter`). `role_names=None` → whole pool (superuser); `[]` → 0. Powers the admin-dashboard `Claimable` column |
| `get_status_counts()` | Global status counts |
| `get_per_type_status_counts()` | Status counts per type |
| `get_per_type_unique_users()` | Unique user count per type |

## Constraint predicates: pre-insert vs post-insert reuse

A count/EXISTS uniqueness or quota check written for creation (candidate row
absent) silently matches the candidate itself when reused after the row is
persisted (claim/assign/update) — `ensure_unique_by` did exactly this at
assignment time, producing listed-but-unclaimable records. Whenever such a
predicate is called with an already-persisted candidate row, it must take an
exclude-self parameter (`exclude_record_id`-style) and have a test asserting
the idempotent re-check case (re-validating an existing row passes).

## RecordTypeRepository Methods

`RecordTypeRepository` overrides `BaseRepository` so that every read eagerly loads
`file_links → file_definition` (helper `_file_links_eager_load()`):

| Method | Description |
|---|---|
| `get(name)` | Get by primary key (name) with eager `file_links`. Raises `RecordTypeNotFoundError` |
| `get_all(skip, limit, **filters)` | All RecordTypes with eager `file_links` |
| `list_all(**filters)` | Same as `get_all` without pagination |
| `find(criteria: RecordTypeFind)` | Search by criteria (returns sequence) |
| `ensure_unique_name(name)` | Raises `RecordTypeAlreadyExistsError` if name is taken |

## Record Invalidation

`invalidate_record(record_id, mode, source_record_id=None, reason=None)`:
- **hard**: `status` -> `pending`, append reason to `context_info` (keeps `user_id`)
- **soft**: only append reason to `context_info` (status unchanged)
- Default reason: `"Invalidated by record #{source_record_id}"`
- `context_info` is appended (newline-separated), never overwritten

## Destructive Operations (delete, cascade)

Reference implementation: `collect_descendants(root_id, for_update=True)` + `delete_records(ids, commit=False)`.

When implementing record/entity deletion with cascade:

- **Row locking**: pass `for_update=True` to `collect_descendants` (which calls `get_with_relations(lock=True)` and `with_for_update()` on the BFS query) — prevents races with concurrent status changes / data submissions
- **Single transaction**: collect descendants → lock → delete files → `delete_records(commit=False)` — all in one `async with session.begin()` block. Never delete files outside the transaction boundary
- **File cleanup**: wrap `Path.unlink()` in `try/except OSError` — files may already be missing (concurrent cleanup, manual removal). Log warnings, don't raise
- **Conflict detection**: if a record is `inwork` (actively being edited), return 409 Conflict rather than silently deleting. Check status **after** acquiring the lock
- **FK behaviour**: `delete_records` issues a single bulk SQL `DELETE` and relies on DB-level `ON DELETE CASCADE` on both `RecordFileLink` and `parent_record_id` (SQLite enforces this only when `PRAGMA foreign_keys=ON`, always set for file-based SQLite — see `clarinet/models/CLAUDE.md`) — no manual reverse-topological deletion needed. `collect_descendants` still walks the full subtree first, so the emitted `deleted` event lists every removed id even though the FK would also catch stragglers

## PatientRepository: auto_id Generation

`PatientRepository.create()` overrides the base `create()` to auto-assign `auto_id` via a
**monotonic counter** that never decreases (even after patient deletion):
- **PostgreSQL**: native `Sequence` (`patient_auto_id_seq`) — `nextval()`.
- **SQLite**: `AutoIdCounter` table (single-row counter, lazy-seeded from `MAX(auto_id)`).

Retries up to 3 times on `IntegrityError` (UNIQUE conflict) as a safety net.
If `auto_id` is explicitly provided, `_advance_counter()` advances the sequence/counter
to at least that value before inserting, preventing future collisions.
