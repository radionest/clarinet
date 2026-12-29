---
applies_to:
  - "clarinet/config/**"
  - "clarinet/config/plan_package.py"
  - "clarinet/config/python_loader.py"
  - "clarinet/config/custom_registry.py"
  - "clarinet/services/schema_hydration.py"
  - "clarinet/services/slicer/context_hydration.py"
  - "clarinet/services/record_data_validation.py"
  - "clarinet/services/recordflow/flow_loader.py"
  - "clarinet/services/pipeline/worker.py"
---

# Config Package Guide

Deep reference: [Project configuration and the clarinet_plan package](../../docs/kb/plan-package.md).

Two mutually exclusive config modes per project:
- **TOML mode** (default): Bidirectional sync — TOML files <-> DB via API
- **Python mode**: Python files = single source of truth, API mutations disabled

## Settings

```python
config_mode: Literal["toml", "python"] = "toml"
config_tasks_path: str = "./tasks/"
config_delete_orphans: bool = False

# Config file locations (relative to config_tasks_path)
config_record_types_file: str = "record_types.py"
config_files_catalog_file: str = "files_catalog.py"
config_context_hydrators_file: str = "slicer_hydrators.py"  # slicer context hydrators
config_schema_hydrators_file: str = "schema_hydrators.py"  # schema hydrators
config_validators_file: str = "validators.py"  # record-data validators
```

All paths are relative to `config_tasks_path` and are imported as
`clarinet_plan.`-prefixed submodules off that single root — never via `sys.path`.
See `docs/kb/custom-code-loading.md`.

## Primitives (`primitives.py`)

User-facing Pydantic BaseModels for Python config files:

```python
from clarinet.flow import FileDef, FileRef, RecordDef

seg_mask = FileDef(pattern="seg.nrrd", level="SERIES", description="Segmentation mask")

defect_segmentation = RecordDef(
    name="defect-segmentation",
    description="Defect segmentation",
    files=[FileRef(seg_mask, "input")],
)
```

- `FileDef`: pattern, multiple, level (str or `DicomQueryLevel`, **required**), description, name (auto-derived), `grid_conform_to` (another `FileDef` — preferred, typo-proof, survives a rename — or its plain name; reduced to a name at config-resolution time since a referenced `FileDef`'s own name isn't assigned until after its module imports), `on_grid_mismatch` (`"conform" \| "delete" \| "reject"`, consulted for OUTPUT files on every submission/update endpoint — `POST`/`PATCH /data`, `POST`/`PATCH /submit` — including the destructive `delete` action on the metadata-only `PATCH /data`; unset = `reject`)
- `FileRef(file, role, required, allow_path_collision)`: binds FileDef to RecordDef with role; role accepts str (`"input"`) or `FileRole` enum; `allow_path_collision` opts a binding out of the default path-collision guard (default False)
- `RecordDef`: full RecordType definition; `role` is user-friendly alias for `role_name`; `level` accepts str or enum; `unique_by`: uniqueness partition set, subset of `{"user", "parent"}`, scoped within the type's own DICOM level (default `{"user", "parent"}`; `None`/TOML `false` disables; an empty set is rejected — use `None` for off, or `max_records=1` for one-per-level); deprecated `unique_per_user=True/False` kwarg still works (translates to `{"user"}`/`None`, emits `DeprecationWarning`, ignored if `unique_by` is also given); `editable`: non-superusers may update a finished record (default True); `shared_editing`: any role-holder may edit any record of this type — each edit reassigns ownership to the editor (requires `'user' not in unique_by`, default False)

## Path Uniqueness Validator (`path_uniqueness.py`)

```python
def validate_output_path_uniqueness(rt: RecordTypeCreate | Any) -> None
```

Fail-fast check run on every `RecordTypeCreate` construction — Python config
load, TOML load, and the API PATCH guard (which re-validates the *merged*
effective state before writing, so a patch that stops satisfying its own
OUTPUT patterns is rejected at PATCH time, not at the next startup). Every
non-collection OUTPUT `FileRef` that hasn't opted out via
`allow_path_collision=True` must embed the placeholder that discriminates
coexisting records of that RecordType, or `RecordConstraintViolationError` is
raised:

- `{id}` anywhere in the pattern always passes (a record's own id is globally unique).
- `"user"` in `unique_by` requires `{user_id}`.
- `"parent"` in `unique_by` + `parent_required=True` requires `{parent_id}`
  (the FK column, resolvable independent of whether the parent was loaded) —
  `{origin_type}` only names the parent's *type*, never a same-type instance,
  so it never satisfies this.
- An OUTPUT file whose own `level` is coarser than the RecordType's requires
  the RecordType's own level-UID placeholder.
- `unique_by=None` with `max_records` allowing 2+ coexisting records requires
  `{id}` — nothing else distinguishes the rows.

**String coercion:** `level` and `role` fields accept plain strings (`"SERIES"`, `"input"`) — validators coerce to enums automatically.

**Backward compat aliases:** `File = FileDef`, `RecordTypeDef = RecordDef` (old names still work).
When searching for usages of `FileDef` or `RecordDef`, always search for both the canonical
name and the alias (e.g., `(FileDef|File)\(`) — tests and user configs may use either.

**Single-file mode:** If no `files_catalog.py` exists, FileDef names are auto-derived from `record_types.py`.

## Grid Conformance Validator (`grid_conformance.py`)

```python
def validate_grid_conformance(rt: RecordTypeCreate | Any) -> None
```

Fail-fast check run in the same `RecordTypeCreate` model validator as
`validate_output_path_uniqueness` above — Python config load, TOML load, and
RecordType `POST`/`PATCH`. For every file that sets `grid_conform_to`,
rejects (naming the RecordType and the declaring file) when: the reference
isn't bound to this RecordType (an unknown name and a name bound to a
different RecordType raise the identical error); it's a self-reference;
either side's effective level (own `level`, or the RecordType's when unset)
is finer than the RecordType's own level, or the reference's finer than the
declaring file's; either side has `multiple=True`; either pattern isn't a
grid-readable format (`.nii`, `.nii.gz`, `.nrrd`); the reference itself
declares `grid_conform_to` (chains/cycles unsupported); or `on_grid_mismatch`
is set without `grid_conform_to`. An INPUT referencing an OUTPUT of the same
type logs a `WARNING` (legal, but the record stays `blocked` until that
OUTPUT exists).

Runtime enforcement, the OUTPUT decision table, and the adoption order:
[`docs/grid-workflows.md`](../../docs/grid-workflows.md#runtime-grid-conformance-enforcement).

## Reconciler (`reconciler.py`)

```python
async def reconcile_record_types(
    config_items: list[RecordTypeCreate],
    session: AsyncSession,
    *,
    delete_orphans: bool = False,
) -> ReconcileResult
```

Algorithm: SELECT all → for each config: CREATE if new, UPDATE if changed, skip if identical → orphans warned/deleted → single commit.

Before touching the DB, `validate_shared_file_definitions` rejects
(`RecordConstraintViolationError`) a config in which two RecordTypes declare
the same file with different row-level fields (`FILE_DEFINITION_FIELDS` in
`file_schema.py`: pattern, description, multiple, level, `grid_conform_to`,
`on_grid_mismatch`). A `FileDefinition` row is shared by every binder and
upserted once per type in config order, so last-write-wins would flip it on
every reconcile pass and silently drop one type's `grid_conform_to`.
Binding-level fields (role, required, `allow_path_collision`) may differ.

`ReconcileResult`: created, updated, unchanged, orphaned, errors.

Compares fields explicitly set in config. Fields with a concrete (non-None) default additionally heal toward that default when left unset — a DB row that drifted (migration backfill, a past model != server_default mismatch) reconciles on restart; unset nullable fields keep "don't touch DB" (issue #389).

## Python Loader (`python_loader.py`)

```python
async def load_python_config(folder: Path) -> list[RecordTypeCreate]
```

Expected folder structure (default):
```
tasks/
    files_catalog.py   # FileDef instances (optional)
    record_types.py    # RecordDef instances
```

Or single-file mode:
```
tasks/
    record_types.py    # Both FileDef and RecordDef instances
```

Custom file locations via settings (paths relative to `config_tasks_path`):
```
tasks/
    definitions/
        files_catalog.py    # config_files_catalog_file = "definitions/files_catalog.py"
        record_types.py     # config_record_types_file = "definitions/record_types.py"
```

- Imports through the `clarinet_plan` anchor (`plan_package.py`) — catalog +
  `record_types` via `_ensure_record_types_imported(folder)`, no `sys.path`
  (full contract: `docs/kb/custom-code-loading.md`)
- Fail-fast: a broken `record_types.py`/`files_catalog.py` raises `ConfigLoadError`
  (→ `StartupError` in lifespan) instead of silently reconciling zero record types
- `files_catalog.py` imports as a `clarinet_plan.` submodule, cached so
  `record_types.py` can import it (e.g. `from clarinet_plan.files_catalog import seg`)
- File names auto-derived from variable names (in `files_catalog.py` or `record_types.py`)
- Resolves `data_schema`: dict as-is, `.json` path, or `{name}.schema.json` sidecar

`plan_package.py` — the `clarinet_plan` anchor machinery (activate/ensure/
deactivate, `module_name_for`, `import_plan_module`). `custom_registry.py` —
`CustomCodeRegistry[T]`: single owner for the three decorator registries (schema
hydrators, slicer context hydrators, record validators). See
`docs/kb/custom-code-loading.md`.

## TOML Exporter (`toml_exporter.py`)

```python
async def export_record_type_to_toml(rt: RecordType, folder: Path) -> Path
async def export_data_schema_sidecar(rt: RecordType, folder: Path) -> Path | None
async def export_ui_schema_sidecar(rt: RecordType, folder: Path) -> Path | None
async def delete_record_type_files(name: str, folder: Path) -> list[Path]
```

- Uses `tomli_w` for TOML serialization
- `data_schema` → separate `{name}.schema.json` sidecar
- `ui_schema` → separate `{name}.ui_schema.json` sidecar (formosh presentation hints)
- `file_registry` → `[[file_registry]]` array of tables in TOML

**TOML round-trip is sidecar-authoritative.** `_record_type_to_toml_dict`
intentionally omits `data_schema` and `ui_schema` — when an admin edits a
RecordType through the API in TOML mode, the rewritten `{name}.toml` carries
scalars/file_registry only, and both schemas come from their sidecars.
Operators who keep `data_schema = { ... }` or `ui_schema = { ... }` inline in
TOML will see those inline values disappear from the body after the first API
edit (the sidecar files now hold the canonical value). This mirrors the
pre-existing behavior for `data_schema`.

## API Guards

`require_mutable_config(request)` in `dependencies.py`:
- Raises `AuthorizationError` (→ 403) if `config_mode == "python"`
- Applied to `POST /types`, `PATCH /types/{id}`, `DELETE /types/{id}`

In TOML mode, these endpoints also trigger background TOML export/delete.

## Bootstrap Integration

`reconcile_config()` in `bootstrap.py`:
- Dispatches by `settings.config_mode`
- TOML: discover files → load → resolve file refs → reconcile
- Python: `load_python_config()` → reconcile
- Called from `app.py` lifespan, stores mode in `app.state.config_mode`

## Custom Code Loading from `plan/`

How downstream-project Python files (`plan/` a.k.a. `settings.config_tasks_path`)
are imported at startup. Single owner: the anchor package in
`clarinet/config/plan_package.py` + `CustomCodeRegistry` in
`clarinet/config/custom_registry.py`. **Never open-code an importlib dance and
never touch `sys.path` in a loader** — that's how the hydrators-silently-missing
incident happened.

## `plan/` is the single `clarinet_plan` root

At startup an in-memory anchor package `clarinet_plan` is installed whose
`__path__` is the ONE root — `settings.config_tasks_path`. Every plan file is an
ordinary submodule imported only from that root:

```python
from clarinet_plan.record_types import master_model
from clarinet_plan.utils.study_type import classify
from clarinet_plan.workflows.ct_flow import ...
from .callbacks import notify          # relative imports also work
```

No directory is ever placed on `sys.path`. Consequences: the "wrong directory on
sys.path" bug class is inexpressible; stdlib shadowing (`plan/logging.py`) cannot
happen; a file has exactly one dotted name; cross-flow imports work in both
directions (native module cache ⇒ exactly-once execution, no sorted-order limit).

Sibling-by-stem imports (`from record_types import ...`, `from tasks import ...`)
do **not** exist — a leftover one raises `ConfigLoadError` with a migration hint
naming the `clarinet_plan.`-prefixed spelling.

## Anchor machinery (`plan_package.py`)

- `activate_plan_package(root)` — startup / worker entry. Guards against a real
  installed `clarinet_plan` distribution → purges any old anchor + submodules →
  installs a fresh anchor rooted at `root` → `invalidate_caches()`. The anchor is
  always recreated (a stale anchor holds submodule attributes).
- `ensure_plan_root(folder)` — first line of every loader. No anchor → activate;
  `folder` == root or a descendant → no-op (+ `invalidate_caches()`); `folder`
  outside root → `ConfigLoadError` (this enforces *recordflow_paths inside
  config_tasks_path*).
- `deactivate_plan_package()` — purge anchor + submodules (test sanitation).
- `module_name_for(path)` — path → canonical `clarinet_plan.*` dotted name.
  **Owns validation**: every path segment must be a valid non-keyword identifier
  (errors name the *file/dir* to rename); rejects a `X.py` + `X/` collision and
  paths outside the root.
- `import_plan_module(dotted, *, path_hint=)` — `import_module` + error
  classification → `ConfigLoadError` (plan-module-missing vs transitive
  third-party miss vs module/dir collision), with the migration hint.

Threading invariant: activate/ensure/deactivate mutate global import state — call
only from startup or test setup, never from request handlers / background tasks.
Running a plan file directly (`python plan/validators.py`) is unsupported (no
anchor in that process).

## `CustomCodeRegistry[T]` (`custom_registry.py`)

One instance per decorator family; the decorator and `load_*` function in each
domain module are thin shims over it:

| Module | Instance | File setting | Default file → `sys.modules` name |
|---|---|---|---|
| `services/schema_hydration.py` | `_HYDRATOR_REGISTRY` | `config_schema_hydrators_file` | `schema_hydrators.py` → `clarinet_plan.schema_hydrators` |
| `services/slicer/context_hydration.py` | `_SLICER_HYDRATOR_REGISTRY` | `config_context_hydrators_file` | `slicer_hydrators.py` → `clarinet_plan.slicer_hydrators` |
| `services/record_data_validation.py` | `_VALIDATOR_REGISTRY` | `config_validators_file` | `validators.py` → `clarinet_plan.validators` |

(`sys.modules` name is derived by `module_name_for` from the file's path under
the root — a file in a subdir like `definitions/record_types.py` becomes
`clarinet_plan.definitions.record_types`.)

API: `register(name, value, *, replace=True)` (hydrators replace; validators
pre-check duplicates in the decorator and use `replace=False`), `load_from(folder)`,
`get`, `names()`, `clear`, `snapshot()`/`restore()` (test fixtures). `load_from`
suppresses the "registered nothing" warning **only** on a cache hit against a
*non-empty* registry; a cache hit against an *empty* registry still warns (the
#352 silent-degradation shape). RecordFlow registries (`RECORD_REGISTRY` etc.)
are NOT instances — cleared once per load cycle, different lifecycle.

The `study_series` schema hydrator is the only built-in living in a registry.
`schema_hydration._register_builtin_hydrators()` registers it at import time and
again from the lifespan after `clear()`.

## Lifecycle

| Who | What |
|---|---|
| lifespan (`app.py`) | `activate_plan_package(config_tasks_path)` → `_ensure_record_types_imported()` → clear 3 registries + `_register_builtin_hydrators()` → `_load_plan_registries()`, all before `reconcile_config()` |
| `run_worker` (`worker.py`) | `activate_plan_package(config_tasks_path)` → `load_task_modules()` (which calls `_ensure_record_types_imported()` first) |
| each loader | `ensure_plan_root(its folder)` first (self-activation for direct test calls) |
| tests | autouse `_plan_package_sanitation` fixture → teardown `deactivate_plan_package()` |

`_ensure_record_types_imported()` (in `python_loader.py`) imports the catalog +
`record_types` modules and assigns FileDef names — must run **before** any file
that transitively imports `record_types` (e.g. `validators.py`), else module-level
reads of `FileDef.name` see `""`.

## Fail-fast contract

A broken plan file must crash startup, never degrade silently:

- loaders raise `ConfigLoadError` (`clarinet/exceptions/domain.py`, subclass of
  `ConfigurationError`; original error in `__cause__`)
- multi-file loaders (`load_and_register_flows`, `worker.load_task_modules`)
  attempt every file/path, then raise one `ConfigLoadError.aggregate(...)`
  (individual errors kept on `.failures`)
- a file that imports cleanly but registers nothing logs a WARNING
- `reconcile_config` (`bootstrap.py`) validates RecordType references against the
  populated registries via `_validate_registry_refs` — `data_validators`,
  `slicer_context_hydrators`, and `x-options.source` names inside `data_schema`
  (schema hydrators) raise `ConfigurationError` on unknown names; loaders
  therefore run BEFORE reconcile in the lifespan. Boundary: the guard covers
  config-defined RecordTypes only — types mutated via the API (TOML mode) and
  orphaned DB rows are caught only by the runtime ERROR/WARNING log
- `app.py` lifespan converts `ConfigLoadError` — and any other `ConfigurationError`
  or `RecordConstraintViolationError` raised by `reconcile_config` — →
  `StartupError(component="Config", disableable=False)`; `worker.run_worker`
  converts `ConfigLoadError` → `SystemExit(1)`

## Test sanitation

- The autouse `_plan_package_sanitation` conftest fixture calls
  `deactivate_plan_package()` after every test — replaces all ad-hoc
  `monkeypatch.delitem(sys.modules, "...")` cleanups.
- snapshot/restore registries: `saved = REG.snapshot()` … `REG.restore(saved)`
  (validator version is the `isolated_validator_registry` conftest fixture).
- Loaders take a `folder`; tests that load flow files in a tmp dir monkeypatch
  **both** `config_tasks_path=tmp_path` and `recordflow_paths=[tmp_path]` (or a
  subdir), so the flow path lives inside the anchor root.
- Re-reading a changed plan file means re-importing it; production does this by
  re-activating the anchor at each app start. A test that loads, edits a file,
  then reloads must `deactivate_plan_package()` between the two loads.
