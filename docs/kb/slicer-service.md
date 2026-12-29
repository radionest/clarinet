---
applies_to:
  - "clarinet/services/slicer/**"
  - "clarinet/services/slicer/context*.py"
  - "clarinet/services/slicer/service.py"
  - "tasks/**/slicer_hydrators.py"
  - "plan/**/slicer_hydrators.py"
---

# Slicer Service Guide

Deep reference: [Imaging stack](../../../docs/kb/imaging-stack.md).

## Overview

HTTP-based integration with **3D Slicer** desktop application. Sends Python scripts to Slicer's built-in web server (`POST /slicer/exec`) and returns JSON responses. Router uses `build_slicer_context_async()` for DB-backed context hydration.

## Architecture (6 files)

| File | Role |
|------|------|
| `client.py` | `SlicerClient` — async httpx2 wrapper for Slicer HTTP API |
| `service.py` | `SlicerService` — orchestrator: prepends helper DSL + context vars to scripts |
| `helper.py` | `SlicerHelper` DSL — runs **inside Slicer**, not in Clarinet. Read as text and sent as script payload |
| `context.py` | `build_slicer_context()` (sync) + `build_slicer_context_async()` (async, with hydration) |
| `context_hydration.py` | Decorator-based registry for async context enrichment hydrators |
| `correspondence_bundle.py` | Flattens the image `correspondence/` engine to injectable text for opt-in Slicer bundling via `build_correspondence_bundle()` |

**Flow:** Router → `build_slicer_context_async(record_read, session)` → sync `build_slicer_context()` + async hydrators → `SlicerService.execute()` → builds script (helper + context + user code) → `SlicerClient.execute()` → HTTP POST to Slicer

Context builder and hydration details: [Context Builder](#context-builder-contextpy) and [Context Hydration](#context-hydration-context_hydrationpy) below (read when editing context files).

## Key Details

- **Slicer URL** is per-request: `http://{client_ip}:{settings.slicer_port}` (each user has local Slicer)
- **Client is short-lived**: new `SlicerClient` per request via `async with` (no connection pooling)
- **Helper caching**: `SlicerService.__init__` reads `helper.py` once from disk
- **DI**: `SlicerServiceDep` in `dependencies.py`, factory `get_slicer_service()` — no DB session needed

## Settings (`clarinet/settings.py`)

```python
slicer_port: int = 2016  # Default Slicer web server port
slicer_timeout: float = 10.0  # HTTP timeout (seconds)
slicer_script_paths: list[str]  # Additional script directories (unused currently)
storage_path_client: str | None  # Legacy global fallback for the prefix
# that replaces the server POSIX path in
# Slicer context. Overridden per-request
# by the X-Clarinet-Storage-Path-Client
# header, else the deployment-scoped
# storage-path cookie (frontend ↔
# `/settings` page → per-project localStorage).
```

### Per-client storage path override

Slicer-bound endpoints (`/slicer/records/{id}/open`, `/slicer/records/{id}/validate`,
`/records/{id}/submit`) accept an optional `X-Clarinet-Storage-Path-Client` header.
The frontend stores the value in per-project `localStorage`
(`utils/client_settings.gleam`) under a key namespaced by the app's base
path (`storage.prefix_for`), so apps under different sub-paths of one host
keep separate values, and injects the header only on the
Slicer-bound requests (open/validate, submit) via
`api/http_client.build_slicer_request`; it also mirrors the value into a
deployment-scoped cookie (`clarinet_storage_path_client` on root,
`clarinet_storage_path_client_<lowercase hex of the base path>` under a
sub-path) — the mirror exists only for header-less formosh submits of
editable forms with a `slicer_result_validator` (`record_types/edit` does not
use this dependency). The cookie name comes from
`storage_cookie_name_for_base_path`; its `base_path` is the same `root_path`
value used by `create_app` and `<base href>`. A sub-path backend never reads
the root's `Path=/` cookie: the `Cookie` header carries no `Path` attribute
and same-name cookies resolve last-wins server-side, so cookie order cannot
be relied upon (RFC 6265 §4.2.2). The backend reads it through
`ClientStoragePathDep`,
which already picks the non-empty header, else the deployment-scoped cookie,
and forwards the result as `client_storage_path` to
`build_slicer_context_async()`.
`get_client_storage_path` enforces ≤512 bytes and printable ASCII
(0x20–0x7E) and rejects silently rather than raising, so a bad header cannot
break the unrelated endpoints that share the dependency.
Fallback order inside `build_slicer_context_async`:

1. `client_storage_path` (header or scoped cookie, resolved by the
   dependency) — wins if set.
2. `settings.storage_path_client` — global, legacy; used only when the
   dependency returned `None`.
3. `None` — no translation (server paths shipped verbatim).

Set the header to whatever the user's Slicer can actually open: UNC
(`//host/share`) on Windows, a mounted POSIX path or `smb://host/share`
on Linux, drive letter, etc. The backend doesn't validate the value —
Slicer is the authority on what works locally.

On a sub-path the frontend re-mirrors the stored value into the scoped
cookie at startup, so saves made after #653 migrate automatically — only a
sub-path browser that last saved before #653 (only the old unscoped cookie,
no path-scoped localStorage) may see an empty Settings field once until an
explicit Save. The session cookie is scoped to `root_url` for the same
reason — see [Session management](./auth-and-sessions.md#session-management).

## Exceptions (`clarinet/exceptions/domain.py`)

- `SlicerError` — base (non-200 response)
- `SlicerConnectionError(SlicerError)` — connect/timeout failure
- `SlicerSegmentationError(SlicerError)` — segmentation-specific
- `ScriptError(SlicerError)` — script execution error
- `NoScriptError(ScriptError)` — record type has no `slicer_script` or `slicer_result_validator`
- `ScriptArgumentError(ScriptError)` — invalid script arguments

## Helper DSL (`helper.py`)

Runs inside Slicer Python environment. Has `_Dummy` fallback for testing outside Slicer.

Full method API + VTK pitfalls: `clarinet/docs/slicer-helper-api.md` (read when editing `helper.py`).

Key methods: `SlicerHelper(working_folder)`, `load_volume()`, `create_segmentation()`, `load_segmentation()`, `setup_editor()`, `detect_overlaps()`, `subtract_segmentations()`, `load_study_from_pacs()`, `load_series_from_pacs()`, `set_dual_layout()`, `align_by_center()`, `setup_segment_focus_observer()`.

`load_study_from_pacs()` and `load_series_from_pacs()` auto-set first `vtkMRMLScalarVolumeNode` as `_image_node`.

## PacsHelper (`helper.py`)

DIMSE (C-FIND + C-GET/C-MOVE) integration via `ctkDICOMQuery` / `ctkDICOMRetrieve`.

- `PacsHelper(host, port, called_aet, calling_aet, retrieve_mode, move_aet)` — explicit connection params (for testing)
- `PacsHelper.verify() -> bool` — C-ECHO connectivity test; logs diagnostics on failure
- **Retrieve modes** (`dicom_retrieve_mode` setting / `CLARINET_DICOM_RETRIEVE_MODE`):
  - `c-get` (default) / `c-move` — per-series retrieve
  - `c-get-study` / `c-move-study` — study-level retrieve (for PACS rejecting series-level associations)
- `PacsHelper.from_slicer(server_name=None)` — reads PACS config from `QSettings` (`DICOM/ServerNodes/*`) as a **workaround** for `ctkDICOMVisualBrowser` not reflecting user-configured servers; picks first query/retrieve-enabled server or falls back to first server. Each user configures PACS once in `Edit > Application Settings > DICOM`. Logs via `_pacs_log` (`logging.getLogger("clarinet.slicer.pacs")`)
- `retrieve_study(study_instance_uid)` → **local-first**: checks `slicer.dicomDatabase` for existing series, falls back to C-FIND + retrieve from PACS using `retrieve_mode` strategy
- `retrieve_series(study_instance_uid, series_instance_uid)` → **local-first**: checks `slicer.dicomDatabase.filesForSeries()`, falls back to retrieve from PACS using `retrieve_mode` strategy
- Called internally by `SlicerHelper.load_study_from_pacs()` and `load_series_from_pacs()` — not used directly by scripts

### Local-first lookup strategy

Both `retrieve_study()` and `retrieve_series()` check Slicer's local DICOM database (`slicer.dicomDatabase`) before contacting the PACS server. If data is found locally, it is loaded directly via `DICOMUtils.loadSeriesByUID()`, avoiding network round-trips. This makes reopening previously loaded studies/series near-instant.

### PACS configuration

Hybrid approach: PACS server params (`pacs_host`, `pacs_port`, `pacs_aet`) are injected from Clarinet `settings.py` into context variables by `build_slicer_context()`. The `_get_pacs_helper()` function reads these globals at runtime for server connection, but always reads `calling_aet` and `move_aet` from Slicer's QSettings via `PacsHelper.from_slicer()` — each user's Slicer has its own AE title for C-MOVE destination.

Fallback: if context variables are absent (standalone/manual usage), `PacsHelper.from_slicer()` provides all params from Slicer's QSettings.

**The context branch always wins for API-driven calls**: `build_slicer_context()` injects `pacs_host`/`pacs_port`/`pacs_aet` unconditionally (defaults `localhost:4242` / `ORTHANC`), so the full QSettings fallback is only reachable for scripts sent without `context=`. Deployments that configured PACS only in Slicer's QSettings must set `CLARINET_PACS_HOST`/`PORT`/`AET` — otherwise record-open PACS loads target the defaults. Injected context keys are scoped to a single `execute()` call: `_build_script` pops them in a `finally`, so they never leak into later scripts or manual console sessions.

**Usage via POST /exec:**
```json
{
  "script": "s = SlicerHelper('/tmp')\nloaded = s.load_study_from_pacs('1.2.840...')"
}
```

## Router Endpoints (`clarinet/api/routers/slicer.py`)

- `POST /exec` — execute script with helper DSL prepended; optional `include_correspondence: bool` requests the correspondence-engine bundle; `/records/{record_id}/open`, `/records/{record_id}/validate`, and the submit-path validator always include it (D9, slicer-engine-parity)
- `POST /exec/raw` — execute raw script (no helper). **Known limitation:** raw scripts skip the runner wrapper, so a raw script that assigns no `__execResult` returns whatever the previous *wrapped* call left in Slicer's reused namespace (the wrapper's propagation line writes there permanently), not `{}`. Low impact — raw responses are never merged into `record.data`, and `/clear` discards the response — but don't rely on the `{}` default for raw scripts.
- `POST /clear` — clear the Slicer scene (sends `slicer.mrmlScene.Clear(0)` via `execute_raw`)
- `GET /ping` — check Slicer reachability
- `POST /records/{record_id}/open` — load record workspace in Slicer (uses `build_slicer_context_async()` + `record_type.slicer_script`, 60s timeout). Raises `NoScriptError` if no script configured.
- `POST /records/{record_id}/validate` — run `record_type.slicer_result_validator` (same context/timeout pattern). Raises `NoScriptError` if no validator configured.

## Testing

- Unit tests: `tests/test_slicer_context.py` — `build_slicer_context()` and `build_slicer_context_async()` with mocked settings
- Unit tests: `tests/test_slicer_context_hydration.py` — registry, decorator, loader, error handling
- Integration tests: `tests/integration/test_slicer_*.py`, `tests/integration/test_record_working_folder.py`
- E2E tests: `tests/e2e/test_slicer_pacs_workflow.py` — Slicer ↔ PACS (C-GET/C-MOVE) without mocks: PacsHelper retrieval, load_study/series_from_pacs, record-open API, backend C-MOVE → Slicer load
- Helper has `_Dummy` stubs so `helper.py` is importable without Slicer
- All slicer tests use `xdist_group("slicer")` for parallel safety — single Slicer instance shared across tests

### E2E test patterns

- Scripts return results via `__execResult = {...}`, NOT `print(json.dumps(...))`
- Use `_pacs_helper_script_block()` for explicit PacsHelper params
- Use `_monkey_patch_from_slicer_block()` for overriding `from_slicer()`
- Pass Clarinet PACS context via `execute(context=...)` — inline assignments in the script body land in the per-call `_ns` namespace and are invisible to helper functions like `_get_pacs_helper()`

## `__execResult` Result-Merging Contract

`slicer_result_validator` scripts can return extra fields via `__execResult = {...}`.
Those keys are merged into `record.data` before the record is saved. This replaces
HTTP callbacks from the validator (which are impossible in practice — see "Why
HTTP-callbacks from validators are unsupported" below).

### Flow

1. Inspector edits in Slicer → `POST /api/records/{id}/submit` (or `POST /api/records/{id}/data`).
2. `_process_submission` validates `data` against the record-type schema (pass 1).
3. `slicer_result_validator` runs in Slicer. The script may:
   - Raise → propagates as `SlicerError` → 422.
   - Assign `__execResult = {field: value, ...}` to write fields into `record.data`.
4. Framework merges `__execResult` over `validated_data` — **validator wins** on
   key collisions.
5. Framework re-runs `rt_service.validate_record_data()` on the merged dict
   (pass 2). Validator-injected values pass through the same JSON Schema and
   custom Python validators as user-submitted fields.
6. Record is persisted.

### Canonical use case — `ui:widget: "hidden"` in the UiSchema

A field marked `ui:widget: "hidden"` in the record type's UiSchema is excluded
from the rendered form. The validator computes the value and provides it via
`__execResult` — the framework merges it into `record.data` and re-validates.
Presentation hints live in the UiSchema only: formosh removed its `x-*` JSON
Schema extensions in 0.11, so a leftover `"x-widget": "hidden"` in the schema
is ignored and the field renders.

```json
// plan/schemas/cropping-box.schema.json
{
  "type": "object",
  "properties": {
    "x_min": { "type": "number" },
    "x_max": { "type": "number" },
    "y_min": { "type": "number" },
    "y_max": { "type": "number" },
    "z_min": { "type": "number" },
    "z_max": { "type": "number" }
  }
}
```

```json
// plan/schemas/cropping-box.ui_schema.json — the record type's ui_schema
// points here; a {name}.ui_schema.json sidecar next to the config works too
{
  "x_min": { "ui:widget": "hidden" },
  "x_max": { "ui:widget": "hidden" },
  "y_min": { "ui:widget": "hidden" },
  "y_max": { "ui:widget": "hidden" },
  "z_min": { "ui:widget": "hidden" },
  "z_max": { "ui:widget": "hidden" }
}
```

**Do not mark validator-filled fields as `required`** — the first validation
pass runs against the (empty) submitted form, before Slicer runs. Required
hidden fields would fail with `422: '...' is a required property` and the
validator would never be invoked. If you want a presence guarantee, use a
custom Python validator with `run_on_partial=False`, which runs on the
merged dict during the second validation pass.

```python
# plan/validators/cropping_box_validator.py
roi = slicer.util.getNodesByClass("vtkMRMLMarkupsROINode")[0]
center, size = [0.0] * 3, [0.0] * 3
roi.GetCenterWorld(center)
roi.GetSizeWorld(size)
__execResult = {
    "x_min": center[0] - size[0] / 2.0,
    "x_max": center[0] + size[0] / 2.0,
    "y_min": center[1] - size[1] / 2.0,
    "y_max": center[1] + size[1] / 2.0,
    "z_min": center[2] - size[2] / 2.0,
    "z_max": center[2] + size[2] / 2.0,
}
```

No HTTP callbacks, no `clarinet_api_url` / `clarinet_auth_cookie` injection.

### Conflict policy

On overlapping keys between `__execResult` and user-submitted `data` —
**validator wins**. This is intentional: hidden fields are authoritative and
not editable by the inspector. If a non-hidden key happens to collide, the
validator override is still applied; if that's not desired, the validator
should not return that key. The override is still subject to the second
validation pass — see "Error semantics" below.

### Error semantics

- Validator raises `Exception` → Slicer returns 500 → `SlicerError` → 422.
- `__execResult` carries a value that fails schema/custom validation →
  `RecordDataValidationError` → 422 with structured `errors` (field paths
  include validator-injected keys, just like form fields).
- `__execResult` is empty / unset → merge is skipped; behaviour unchanged.

### Why HTTP-callbacks from validators are unsupported

The validator runs between two save phases: the record is `inwork`, and the
`pending → finished` (or `inwork → finished`) transition has not happened yet.
At that exact moment:

- `POST/PUT/PATCH /data/prefill` rejects the record (requires `pending` /
  `blocked`).
- `PATCH /data` rejects (requires `finished`).
- `POST /data` would succeed but recursively triggers another submission.

`__execResult` merging is the only consistent path for a validator to write
into `record.data`.

## Slicer — Context Builder & Hydration Reference

## Context Builder (`context.py`)

`build_slicer_context(record: RecordRead) -> dict[str, Any]` assembles the context dict in layers:

1. **Standard vars** (auto, by DICOM level):
   - `record_id` — always
   - `working_folder` — always
   - `study_uid` — for STUDY and SERIES level
   - `series_uid` — for SERIES level only
2. **File paths from file_registry** (auto): each `FileDefinition.name` -> resolved absolute path via `Files`
3. **`output_file`** (auto): first OUTPUT file from file_registry — convenience alias for scripts
4. **Custom `slicer_script_args`** (template-resolved with all vars above)
5. **Custom `slicer_result_validator_args`** (same)

`build_slicer_context_async(record, session)` wraps the sync function and runs any `slicer_context_hydrators` registered on the record type.

Uses `Files` from `clarinet/files/` (100% sync, no DB / pipeline / broker imports).

### Script variable naming convention

Scripts use **FileDefinition names** as variable names (e.g. `segmentation_single`, `master_model`, `master_projection`).
The generic `output_file` alias points to the first OUTPUT file — useful for scripts shared across record types.

### Helper: `build_template_vars(record)`

Provides the placeholder set for custom Slicer-arg resolution (UX layer
— falls back to raw UIDs when anonymization has not yet propagated):
`patient_id`, `patient_anon_name`, `study_uid`, `study_anon_uid`,
`series_uid`, `series_anon_uid`, `user_id`, `clarinet_storage_path`.

Backend callers that want strict semantics resolve paths through
`Files(record)` directly — it raises `AnonPathError` for
non-anonymized records.

## Context Hydration (`context_hydration.py`)

Decorator-based registry for async context enrichment. Mirrors `clarinet/services/schema_hydration.py`.

### Components

- `SlicerHydrationContext(frozen dataclass)` — holds `StudyRepository` and `RecordRepository`; created via `.from_session(session)`
- `@slicer_context_hydrator("name")` — registers an async function that returns `dict[str, Any]` to merge into context
- `hydrate_slicer_context(context, record, session, names)` — runs named hydrators sequentially, merges results
- `load_custom_slicer_hydrators(folder)` — loads `slicer_hydrators.py` (the `config_context_hydrators_file` default) from the tasks folder at startup as the `clarinet_plan.slicer_hydrators` submodule; raises `ConfigLoadError` on a broken file (loading contract: `docs/kb/custom-code-loading.md`)

### RecordType field

`RecordType.slicer_context_hydrators: list[str] | None` (JSON column) — list of hydrator names to run.
Set in `RecordDef` config: `slicer_context_hydrators=["patient_first_study"]`.
Names are validated at startup: `reconcile_config` fail-fasts with `ConfigurationError`
on any name missing from the registry (hydrators load before reconcile). Boundary:
config-defined RecordTypes only — types mutated via the API (TOML mode) and orphaned
DB rows are caught only by the runtime ERROR log in `hydrate_slicer_context`.

### Writing a hydrator

```python
from clarinet.services.slicer.context_hydration import (
    SlicerHydrationContext, slicer_context_hydrator,
)

@slicer_context_hydrator("patient_first_study")
async def hydrate_patient_first_study(record, context, ctx):
    studies = await ctx.study_repo.find_by_patient(record.patient_id)
    if not studies:
        return {}
    first = sorted(studies, key=lambda s: s.date or "")[0]
    return {"best_study_uid": first.anon_uid or first.study_uid}
```

## exec scope in `_build_script` (`service.py`)

Slicer reuses a single exec-namespace across all HTTP calls (see the `_current_helper` guard in helper.py). `_build_script` assembles the script as follows:

1. **helper.py** executes at module level — definitions (`SlicerHelper`, `PacsHelper`, `_get_pacs_helper`, ...) live in the module globals; each helper function's `__globals__` points there too.
2. **Context variables** are injected into module globals (`globals()[key] = value` inside `_run()`): this is the only way helper functions that read `globals()` (e.g. `_get_pacs_helper()`) can see them. Injecting into `_ns` would be invisible to helpers — their `__globals__` is fixed to the module namespace.
3. **The user script** executes via `exec(code, _ns)`, where `_ns = dict(globals())` — a flat per-call copy (a single dict serving as both globals and locals):
   - no local-vs-global distinction → patterns like `slicer = SlicerHelper(...)` don't raise `UnboundLocalError`;
   - heavy VTK objects (~1-3 GB per volume) stay in `_ns` and get garbage-collected after the call, instead of accumulating in the reused namespace;
   - the copy is built AFTER injection — the script sees the context variables.
4. **Cleanup in `finally`**: injected keys are removed from module globals after exec (including when the script raises). Without this, one call's context (record UIDs, file_registry paths, PACS parameters) would leak into every subsequent script and into manual Slicer console sessions; the documented `PacsHelper.from_slicer()` fallback remains reachable.

Only `globals()['__execResult']` is exposed outward — the result channel that Slicer reads after the script runs. This key **is removed from the `_ns` copy before exec** (`_ns.pop('__execResult', None)`), but NOT in `finally`: the line that publishes the result writes it into module globals so Slicer can read it *after* the script finishes — cleaning it up in `finally` would erase the channel too early. Without the pop, the next call's `_ns = dict(globals())` would inherit the previous result, and a script that never assigns `__execResult` would return the stale dict instead of `{}` (the contract is `{}` when the script assigns nothing).

Unit tests for this mechanism: `tests/test_slicer_build_script.py` — the generated script runs against a plain dict with no live Slicer (thanks to the `_Dummy` stubs in helper.py). The file deliberately lives at the `tests/` root: `tests/integration/test_slicer_service.py` is gated by `_check_slicer` and is skipped entirely in CI.
