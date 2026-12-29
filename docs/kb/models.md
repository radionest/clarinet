---
applies_to:
  - "clarinet/models/**"
---

# Models Guide

Deep reference: [Domain model](./domain-model.md) (entities, levels, status lifecycle), [Persistence conventions](./persistence.md) (schema naming, migrations).

## Schema Naming Convention

The `{Model}Base` / `{Model}` / `{Model}Create` / `{Model}Read` / `{Model}Find` /
`{Model}Optional` table with base classes:
[Model schema naming](./persistence.md#model-schema-naming).

## Inheritance

`BaseModel` (`base.py`) and its `empty_to_none` validator, applied to every
subclass: [Model schema naming](./persistence.md#model-schema-naming).

## Computed Fields & Eager Loading

Computed fields belong on the `*Read` response models, not on the ORM class
(the lazy-load errors this avoids): [Model schema naming](./persistence.md#model-schema-naming).

```python
record = await repo.get_with_relations(record_id)
record_read = RecordRead.model_validate(record)
record_read.radiant  # safe — all data is plain Pydantic fields
```

### Path resolution lives in `Files`

`Files(record).dir()` / `Files(record).resolve("def_name")` — full contract:
[`Files` is the entry point for path resolution](./files-and-anonymization.md#files-is-the-entry-point-for-path-resolution).

Always use `selectinload()` in repositories when fetching records for API responses:
```python
select(Record).options(
    selectinload(Record.patient),
    selectinload(Record.study),
    selectinload(Record.record_type),
)
```
Why: [Eager loading](./persistence.md#eager-loading).

## Event Listener: Record Timestamps

`@event.listens_for(Record.status, "set")` in `record.py` stamps the
timestamps — which statuses map to which columns:
[Status lifecycle](./domain-model.md#status-lifecycle).

## Record Level Validation

`RecordBase.validate_record_level` (in `clarinet/models/record.py`) encodes the
level rule, but **never runs** for `table=True` rows — the repository
(`RecordRepository.check_constraints`) enforces it: [Levels](./domain-model.md#levels).

## Parent-Child Relationships

Parent-child behaviour (the `ON DELETE CASCADE` FK, parent validation,
`inherit_user_from_parent` / `parent_required`): [Domain model](./domain-model.md),
[Two inheritance axes](./recordflow.md#two-inheritance-axes),
[RecordType flags](./record-types.md#flags).

Code-level names: the self-referencing `Relationship` pair `parent_record` /
`child_records` on `Record`; `CreateRecordAction` takes `parent_record_id` and
`inherit_user` kwargs.

## Uniqueness Partitions (`RecordType.unique_by`)

`unique_by: frozenset[str] | None`. At the model layer: canonicalized
by `clarinet/models/uniqueness.py::canonical_unique_by`; DB rows store a
sorted JSON list, not a frozenset (`table=True` models skip Pydantic
validation, so `RecordType.unique_by` read off the ORM is the raw list/`None`).

Partition semantics, the bound-tuple rule, `max_records` orthogonality and the
singleton idiom: [RecordType flags and uniqueness](./record-types.md)
([Bound-tuple rule](./record-types.md#bound-tuple-rule),
[`unique_by` and `max_records` are orthogonal](./record-types.md#unique_by-and-max_records-are-orthogonal)).

## Search Models

`RecordFindResult` (in `record.py`) specifies a search criterion for JSON data fields:
- `result_name` — data field name
- `result_value` — expected value (str/bool/int/float)
- `comparison_operator` — `RecordFindResultComparisonOperator` enum (eq/ne/lt/gt/contains)
- `sql_type` — `@computed_field` that infers the SQL type from `result_value` (String/Boolean/Integer/Float) for use in SQLAlchemy JSON cast expressions

`PatientBase.anon_id` — `@computed_field` + `@property` derived from `auto_id`:
```python
f"{settings.anon_id_prefix}_{auto_id}"  # Returns None if auto_id is None
```
**Do NOT remove `@property`** — without it mypy sees the return type as
`Callable[[], str | None]` instead of `str | None` (upstream mypy bug, pydantic#11687).

`Patient.auto_id` — unique non-PK integer, **NOT NULL** at the DB level, typed
`int | None` in Python. The assignment counter and its failure modes:
[Levels](./domain-model.md#levels),
[PatientRepository: auto_id Generation](./repositories.md#patientrepository-auto_id-generation).

## File Registry System

Detailed reference: `clarinet/docs/file-registry.md` (read when editing `file_schema.py`).

The M2M link structure, the `file_links` (ORM) / `file_registry` (DTO) split
and the deprecated `RecordRead.files`: [Files](./domain-model.md#files); the
`selectinload` requirement on those queries: [Eager loading](./persistence.md#eager-loading).

## Record Statuses: `preparing` / `blocked`

The three "not available for work" statuses, their contracts and exit
conditions: [Status lifecycle](./domain-model.md#status-lifecycle).

How a record enters `preparing`:
- Set via `RecordCreate(status="preparing")` or `update_status` / RecordFlow `update_record(status='preparing')`

## Frontend Consistency

When changing `*Read`, `*Create`, or `*Optional` schemas — update the matching
Gleam types: [Model schema naming](./persistence.md#model-schema-naming).

## Primary keys after insert/get — `int | None` typing

The rule (PKs are `int | None` until flush; narrow at the call site, do not
weaken the callee): [Pitfalls](./persistence.md#pitfalls).

Real example: `clarinet/api/routers/dicom.py::_dispatch_background_anonymization` (PR #237).

## Pitfalls

The model-layer pitfalls (`from __future__ import annotations` in `table=True`
files, the `@computed_field` override pattern, `sa_column=Column(JSON)` for
`list`/`dict` fields, `schema_extra` vs `json_schema_extra`):
[Pitfalls](./persistence.md#pitfalls) (the override pattern:
[Model schema naming](./persistence.md#model-schema-naming)).

## SQLite Foreign Key Enforcement

SQLite does not enforce FK constraints by default. `PRAGMA foreign_keys=ON` is
set on every file-based SQLite connection (`db_manager.py`; skipped for the
`:memory:` test pool), so `ON DELETE CASCADE`/`SET NULL` clauses actually run
on SQLite instead of being metadata-only. A write that used to silently leave
a dangling reference now fails outright. A legacy database created before
this pragma took effect may carry dangling rows (e.g. an orphaned child from
a pre-enforcement deletion); at startup `DatabaseManager._audit_sqlite_foreign_keys`
runs `PRAGMA foreign_key_check` and logs a `WARNING` per violation — diagnostic
only, it never aborts startup.

## Additive migrations on populated tables

The rule, the boolean `server_default` pattern, the dialect-aware literals and
the `render_item` / `run_env()` shim, with the regression-test classes:
[Additive migrations on populated tables](./persistence.md#additive-migrations-on-populated-tables).

## Type Aliases (`clarinet/types.py`)

`PortableJSON` and the UUID column rule are stated with the pitfalls:
[Pitfalls](./persistence.md#pitfalls).
